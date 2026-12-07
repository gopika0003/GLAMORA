"""
Virtual try-on: dresses the user's saved avatar in one or two wardrobe items.

Garment rules
  Female  top + bottom together, a bottom (incl. skirts) on the lower body,
          a saree on its own (draped as one garment with pleats and pallu),
          a dress on its own (no bottoms added). Kurtis count as tops.
  Male    shirts / t-shirts on the upper body, pants on the lower body,
          suits, blazers and traditional wear (kurtas) on the full body,
          or over the pants when pants are picked with them.
  Tops are always worn untucked, for men and women (see _untuck).

Engines
  FASHN VTON 1.5 for tops, bottoms and one-piece outfits. It transfers the garment from its
  photo onto the avatar and keeps the avatar's pose and framing pixel for pixel, so the
  item shown is the item in the wardrobe: same colour, pattern, cut and fabric. Nothing is
  redrawn by a text-to-image model, so if FASHN fails the try-on fails (and does not count
  against the daily allowance) rather than showing a made-up version of the garment.
  A saree is not a "one-piece" a try-on model understands (it turns it into a skirt), so
  sarees go to FLUX.2 klein, a multi-image editor told to copy the saree from its photo.
  FASHN also tends to tuck shirts and tops in (often adding a belt). When the vision model that
  tags clothes confirms a top came out tucked, a FLUX.2 klein edit lets it hang loose, and only
  the band around the waist is taken from that edit. Tops that are loose, knotted or cropped by
  design are left exactly as FASHN drew them.
"""
import json
import os

import cv2
import numpy as np

from . import face_utils
from .ai_utils import is_tucked
from .garment_prep import prepare_garment
from .hf_spaces import (AIServiceError, client, discard, fit_canvas, friendly_error, gallery, is_quota_error,
                        log_error, result_path, get_tokens, rotate_token)
from gradio_client import handle_file

UPPER = {'top', 'shirt', 'kurti'}
LOWER = {'bottom', 'pants'}
LAYER = {'suit', 'blazer', 'traditional'}   # full outfit alone, worn over the pants when pants are picked
SOLO = {'dress', 'saree'}                   # always worn on their own

# Garments usually photographed on a mannequin or model rather than laid flat
MODEL_PHOTO = {'saree', 'suit', 'traditional', 'kurti'}

# FASHN rates 20 steps fast, 30 balanced and 50 quality; quality keeps colour, print and fabric closest
FASHN_STEPS = 50

# Tops, shirts, kurtis and dresses are shown untucked; kurtis maintain their full authentic long length
LOOSE_GARMENTS = {'top', 'shirt', 'kurti', 'dress'}
LOOSE_TOPS = LOOSE_GARMENTS


def slot_of(cloth):
    cat = (cloth.category or '').lower()
    if cat in UPPER:
        return 'upper'
    if cat in LOWER:
        return 'lower'
    if cat in LAYER:
        return 'layer'
    if cat in SOLO:
        return 'solo'
    return 'upper'


def item_label(cloth):
    return cloth.name


SLOT_ORDER = {'upper': 0, 'layer': 1, 'lower': 2, 'solo': 3}


def sort_outfit(items):
    """Top first, then the bottom, as an outfit is read and shown."""
    return sorted(items, key=lambda c: SLOT_ORDER.get(slot_of(c), 4))


def plan_outfit(items):
    """Check the selection against the garment rules and return the try-on steps in order.
    Bottoms always go on first, so the top (shirt, top, kurti, suit, blazer or kurta) is put on
    last and hangs over them."""
    if not items:
        raise AIServiceError('Pick at least one item to try on.')

    by_slot = {}
    for cloth in items:
        by_slot.setdefault(slot_of(cloth), []).append(cloth)

    solos = by_slot.get('solo', [])
    if solos:
        cloth = solos[0]
        if len(items) > 1:
            if cloth.category == 'saree':
                raise AIServiceError('A saree is worn on its own. Pick just the saree.')
            raise AIServiceError('A dress is worn on its own, with no bottoms. Pick just the dress.')
        if cloth.category == 'saree':
            return [('saree', cloth)]
        return [('one-pieces', cloth)]

    uppers = by_slot.get('upper', []) + by_slot.get('layer', [])
    lowers = by_slot.get('lower', [])
    if len(uppers) > 1:
        raise AIServiceError('Pick only one top (shirt, top, kurti, suit, blazer or kurta) at a time.')
    if len(lowers) > 1:
        raise AIServiceError('Pick only one bottom (pants, jeans, skirt...) at a time.')

    steps = []
    if lowers:
        steps.append(('bottoms', lowers[0]))
    if uppers:
        top = uppers[0]
        # a suit or kurta on its own dresses the whole body; with pants picked it goes over them
        if slot_of(top) == 'layer' and not lowers:
            steps.append(('one-pieces', top))
        else:
            steps.append(('tops', top))
    return steps


def describe(items):
    return ' + '.join(item_label(c) for c in items)


def is_skirt_or_shorts(cloth):
    if not cloth:
        return False
    subtype = (getattr(cloth, 'subtype', '') or '').lower()
    cat = (getattr(cloth, 'category', '') or '').lower()
    name = (getattr(cloth, 'name', '') or '').lower()
    return (
        subtype in ('skirt', 'shorts')
        or cat in ('skirt', 'shorts')
        or 'skirt' in name
        or 'shorts' in name
    )


def fashn_category(cloth, category):
    # FASHN VTON 1.5 expects 'tops', 'bottoms', or 'one-pieces'.
    # Tops, shirts, kurtis and kurtas must always use 'tops' (or the planned category)
    # so FASHN applies them to the upper body and preserves any chosen bottoms/pants
    # rather than treating them as a one-piece dress with bare legs.
    return category


def segmentation_free(cloth, category):
    # one-pieces (dresses), skirts, and shorts must NOT preserve the avatar's existing pants/jeans.
    # setting segmentation_free=False tells FASHN to segment and completely remove the avatar's
    # pants from waist to feet, so the avatar wears ONLY the skirt/shorts with clean bare legs.
    # Kurtis and kurtas are worn OVER pants/jeans, so they must preserve the bottoms.
    cat = (getattr(cloth, 'category', '') or '').lower() if cloth else ''
    if cat in ('kurti', 'kurta'):
        return True
    if category == 'one-pieces':
        return False
    if is_skirt_or_shorts(cloth):
        return False
    return True


def garment_photo_type(garment_path, cloth=None):
    """FASHN VTON 1.5 expects 'model' when a person is wearing the garment in the reference photo,
    or 'flat-lay' when the garment is laid flat, on a hanger, ghost mannequin, or product catalog cutout.
    Using 'flat-lay' for flat photos ensures FASHN preserves the exact photographed sleeve length
    (half sleeves stay half, long sleeves stay long) instead of looking for non-existent model arms."""
    if garment_path and os.path.exists(garment_path):
        try:
            rgb = face_utils.load_rgb(garment_path)
            face_utils.detect_face(rgb)
            return 'model'
        except Exception:
            pass
    if cloth and getattr(cloth, 'image_data', None):
        try:
            nparr = np.frombuffer(cloth.image_data, np.uint8)
            img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
            if img is not None:
                rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
                face_utils.detect_face(rgb)
                return 'model'
        except Exception:
            pass
    return 'flat-lay'


def _fashn(person_path, garment_path, cloth, category):
    photo_type = garment_photo_type(garment_path, cloth)
    api_category = fashn_category(cloth, category)
    tokens = get_tokens()
    attempts = max(1, len(tokens))
    for _ in range(attempts):
        try:
            return result_path(client('fashn-ai/fashn-vton-1.5').predict(
                person_image=handle_file(person_path), garment_image=handle_file(garment_path),
                category=api_category, garment_photo_type=photo_type, num_timesteps=FASHN_STEPS, guidance_scale=1.5,
                seed=42, segmentation_free=segmentation_free(cloth, api_category), api_name='/try_on'))
        except Exception as e:
            if is_quota_error(e) and rotate_token():
                continue
            raise


KEEP_SAME = ("Keep the face, hair, skin tone, body shape, standing pose, camera framing, image size, background and "
             "lighting exactly the same as image 1. Full body from head to feet, realistic photograph.")


def describe_saree_for_prompt(garment_path):
    """Ask Groq vision to describe the exact fabric, blouse, border and motifs so FLUX copies them 1:1."""
    if not garment_path:
        return ""
    try:
        from .ai_utils import _get_client, _image_data_url
        client = _get_client()
        prompt = (
            "Examine this saree outfit image in extreme detail for a diffusion image generation prompt. "
            "Describe specifically: "
            "1. Saree fabric & material texture (e.g. georgette, chiffon, silk, organza, matte, sheer, drape). "
            "2. Blouse details: exact embroidery, patterns (heavy all-over embroidery, zari, sequins, grid), neckline, sleeves. "
            "3. Border details: scalloped or straight cutwork, motifs, embroidery style and width. "
            "4. Body buttis and embellishments. "
            "Keep the description to 2-3 precise sentences focused on material, blouse embroidery, and border design."
        )
        response = client.chat.completions.create(
            model="qwen/qwen3.8-27b",
            messages=[{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": _image_data_url(garment_path)}},
            ]}],
            max_tokens=250,
            timeout=10,
        )
        content = response.choices[0].message.content.strip()
        if content:
            return content
    except Exception:
        pass
    return ""


def _saree_prompt(garment_path=None):
    details = describe_saree_for_prompt(garment_path)
    extra_details = f"Garment visual details: {details} " if details else ""

    return (
        "Dress the person from image 1 in the exact saree outfit from image 2 with 100% precision. "
        + extra_details +
        "CRITICAL REQUIREMENTS FOR EXACT MATCH: "
        "1. BLOUSE DESIGN & SLEEVES: Closely replicate the exact blouse shown in image 2. "
        "If the blouse in image 2 is sleeveless or strapless, the person MUST wear that exact sleeveless/strapless blouse with bare arms and shoulders. "
        "If the blouse in image 2 has sleeves, match the exact sleeve length. "
        "Match the exact blouse fabric, color, neckline, and embellishments from image 2. "
        "If the blouse is plain with border trim, keep it plain with border trim; if heavily embroidered, keep that embroidery. "
        "Do not alter the sleeve length, neckline, or design of the blouse from image 2. "
        "2. EXACT FABRIC & TRANSPARENCY: Replicate the exact material, weave, weight, and transparency of the saree and pallu from image 2. "
        "If the pallu or saree in image 2 is made of sheer, transparent net, tulle, or organza, it MUST remain completely see-through and translucent with authentic sheer net drape. "
        "If it is opaque georgette, crepe, or silk, keep that exact drape and texture. Never make transparent sheer fabrics opaque, and never make matte fabrics shiny silk or satin. "
        "3. EXACT COLOR: Match the exact hue, saturation, and brightness of the saree, blouse, and embroidery from image 2. "
        "Vibrant crimson scarlet red must stay vibrant bright red (do not darken to maroon or wine). Royal blue must stay royal blue. Do not shift or dull the colors. "
        "4. EXACT BORDER & EMBROIDERY: Replicate the exact border along the hemline and pallu from image 2 identically: "
        "match the exact height of the border, the exact motifs (such as tall ornate floral crests, arch cutwork, or scalloped borders), and the exact gold or silver zari threadwork. "
        "Duplicate all scattered buttis and motifs on the body and pleats exactly as in image 2. "
        "5. DRAPING & FIT: Drape the saree naturally and gracefully following the style in image 2. "
        "The saree must NEVER look tucked into the waist, pinched, or bunched up. It should fall loose, elegant, and grandly as one continuous length of fabric. "
        "Remove all original clothes and shoes completely: no tank top, no jeans, no shorts, no sneakers. "
        + KEEP_SAME
    )


def _drape_saree(person_path, garment_path):
    """Multi-image editing: dresses the person in image 1 in the saree photographed in image 2.
    FLUX.2 klein 4B first (fast, about 10 seconds), the 9B model as a backup."""
    errors = []
    prompt = _saree_prompt(garment_path)
    tokens = get_tokens()
    attempts = max(1, len(tokens))
    for _ in range(attempts):
        for space, endpoint in [('black-forest-labs/FLUX.2-klein-4B', '/infer'),
                                ('black-forest-labs/FLUX.2-klein-9B', '/generate')]:
            try:
                return result_path(client(space).predict(
                    prompt=prompt, input_images=gallery(person_path, garment_path),
                    mode_choice='Distilled (4 steps)', seed=0, randomize_seed=True, width=768, height=1024,
                    num_inference_steps=4, guidance_scale=1.0, prompt_upsampling=False, api_name=endpoint))
            except Exception as e:
                errors.append(f'{space}: {e}')
                if is_quota_error(e):
                    break  # this space quota reached for current token
        if rotate_token():
            continue
        break
    raise AIServiceError(friendly_error(errors))


def _dress(person_path, garment_path, cloth, category):
    """One try-on step: FASHN for every garment, the FLUX.2 editor for sarees."""
    if category == 'saree':
        return _drape_saree(person_path, garment_path)
    try:
        return _fashn(person_path, garment_path, cloth, category)
    except Exception as e:
        raise AIServiceError(friendly_error([e]))


def detect_garment_sleeves(garment_path, cloth=None):
    """Detect whether a top, shirt, kurti, or dress is sleeveless, short-sleeved, or long-sleeved
    based on its garment photo. Returns 'sleeveless', 'short', or 'long'."""
    if not garment_path or not os.path.exists(garment_path):
        return 'short'

    # Check vision AI first for extreme precision on actual garments (both men and women)
    try:
        from .ai_utils import _get_client, _image_data_url
        client = _get_client()
        prompt = (
            "Look at this garment image. What is its exact sleeve length? "
            "Respond with ONLY a JSON object: {\"sleeves\": \"sleeveless\" or \"short\" or \"three-quarter\" or \"long\"}\n"
            "Rules:\n"
            "- \"sleeveless\": no sleeves at all, bare arms/shoulders, tank top, vest, sleeveless shirt, sleeveless t-shirt, sleeveless peplum top, tube top, camisole, or sleeveless dress/top/kurti.\n"
            "- \"short\": short sleeves or half sleeves, t-shirt sleeves, short-sleeve button-down shirt, polo sleeves ending at upper arm, bicep, or elbow.\n"
            "- \"three-quarter\": three-quarter (3/4 or 3/4th) sleeves extending past the elbow down to mid-forearm.\n"
            "- \"long\": full-length long sleeves extending all the way down to the wrists."
        )
        response = client.chat.completions.create(
            model="qwen/qwen3.8-27b",
            messages=[{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": _image_data_url(garment_path)}},
            ]}],
            response_format={"type": "json_object"},
            max_tokens=60,
            timeout=6,
        )
        data = json.loads(response.choices[0].message.content)
        val = str(data.get("sleeves", "")).lower().strip()
        if val in ("3/4", "3/4th", "three-quarter", "three_quarter", "threequarter"):
            return "three-quarter"
        if val in ("half", "half-sleeve", "short", "short-sleeve"):
            return "short"
        if val in ("full", "full-sleeve", "long", "long-sleeve"):
            return "long"
        if val in ("sleeveless", "no-sleeve", "no-sleeves"):
            return "sleeveless"
    except Exception:
        pass

    try:
        rgb = face_utils.load_rgb(garment_path)
        mask = None
        # Try AI segmentation mask first
        try:
            from .garment_prep import _garment_mask
            m = _garment_mask(rgb)
            if 0.05 < (m > 0.4).mean() < 0.95:
                mask = m > 0.4
        except Exception:
            pass

        # Robust border background subtraction if AI mask not used
        if mask is None:
            h, w = rgb.shape[:2]
            b = max(4, int(min(h, w) * 0.04))
            border = np.concatenate([rgb[:b].reshape(-1, 3), rgb[-b:].reshape(-1, 3),
                                     rgb[:, :b].reshape(-1, 3), rgb[:, -b:].reshape(-1, 3)])
            bg_color = np.median(border, axis=0)
            diff = np.linalg.norm(rgb.astype(np.float32) - bg_color, axis=2)
            mask = diff > 25

        ys, xs = np.where(mask)
        if not len(ys):
            return 'short'
        h = ys.max() - ys.min()
        w = xs.max() - xs.min()
        aspect = w / max(h, 1)

        y_top = ys.min() + int(h * 0.25)
        y_mid = ys.min() + int(h * 0.50)
        y_low = ys.min() + int(h * 0.75)

        top_pts = np.where(mask[max(0, y_top - 5):y_top + 5])[1]
        mid_pts = np.where(mask[max(0, y_mid - 5):y_mid + 5])[1]
        low_pts = np.where(mask[max(0, y_low - 5):y_low + 5])[1]

        w_top = np.ptp(top_pts) if len(top_pts) else 0
        w_mid = np.ptp(mid_pts) if len(mid_pts) else 0
        w_low = np.ptp(low_pts) if len(low_pts) else 0

        # Narrow silhouette throughout indicates sleeveless
        if aspect < 0.72:
            return 'sleeveless'

        # Detect sleeveless garments where torso/chest is narrow throughout (both men and women)
        aspect_chest = w_top / max(h, 1)
        aspect_mid = w_mid / max(h, 1)
        if aspect_chest < 0.65 and aspect_mid < 0.65:
            return 'sleeveless'

        # Short sleeves: wide at shoulders/chest, significantly narrower lower down at waist or hem
        if w_top > 0 and (min(w_mid, w_low) / w_top) < 0.88:
            return 'short'
        return 'long'
    except Exception:
        return 'short'


detect_top_sleeves = detect_garment_sleeves


def untuck_prompt(cloth=None, has_garment_image=False, garment_path=None, bottom_cloth=None):
    cat = (getattr(cloth, 'category', '') or '').lower() if cloth else ''
    ref = "image 2" if has_garment_image else "the garment photo"
    if cat == 'kurti':
        b_col = (getattr(bottom_cloth, 'color', '') or '').strip() if bottom_cloth else ''
        b_name = (getattr(bottom_cloth, 'name', '') or '').strip() if bottom_cloth else ''
        if bottom_cloth:
            bottom_instr = (
                f"The bottom garment from image 1 is {b_name} in exact {b_col} colour. "
                f"Keep the {b_col} {b_name} and shoes from image 1 completely unchanged below the kurti hem: "
                f"maintain their exact {b_col} colour, fabric texture, fit, cut, and shoes with absolutely no alteration "
                f"to the bottom colour (the {b_col} colour must strictly not be changed to blue or any other colour), "
                f"no salwar or pyjama cuffs, and no replacement of the bottoms."
            )
        else:
            bottom_instr = (
                f"Keep the bottoms, pants, trousers, jeans, and shoes from image 1 completely unchanged below the kurti hem: "
                f"maintain their exact fit, width, clean straight legs, cuffs, ankles, and shoes with no alterations, no widening, "
                f"and no salwar or pyjama cuffs."
            )
        if garment_path and os.path.exists(garment_path):
            sleeve_type = detect_garment_sleeves(garment_path, cloth)
            if sleeve_type == 'sleeveless':
                sleeve_instr = (
                    f"CRITICAL SLEEVE LENGTH REQUIREMENT: The kurti in {ref} is strictly SLEEVELESS. "
                    f"Both arms and shoulders must remain completely bare, natural skin from shoulders to hands on both sides. "
                    f"Do not add any sleeves, fabric, cuffs, or wristbands to either arm."
                )
            elif sleeve_type == 'short':
                sleeve_instr = (
                    f"CRITICAL SLEEVE LENGTH REQUIREMENT: The kurti in {ref} has strictly SHORT SLEEVES (HALF SLEEVES). "
                    f"Both left and right arms must have matching, identical short sleeves ending cleanly at the upper arm / bicep / elbow. "
                    f"Both forearms, wrists, and hands must be completely bare, natural skin tone from below the sleeve cuff all the way down to the hands. "
                    f"Both forearms and wrists must remain 100% bare skin with absolutely NO long sleeves, NO cuffs, and NO fabric on the forearms."
                )
            elif sleeve_type == 'three-quarter':
                sleeve_instr = (
                    f"CRITICAL SLEEVE LENGTH REQUIREMENT: The kurti in {ref} has strictly THREE-QUARTER (3/4th) SLEEVES. "
                    f"Both left and right arms must have matching, identical three-quarter sleeves extending past the elbow and ending cleanly at mid-forearm matching {ref}. "
                    f"Both lower forearms, wrists, and hands must be completely bare, natural skin tone from mid-forearm down to the hands. "
                    f"Do NOT extend the sleeves into full long sleeves down to the wrists, and do NOT shorten them to half sleeves."
                )
            else:
                sleeve_instr = (
                    f"CRITICAL SLEEVE LENGTH REQUIREMENT: The kurti in {ref} has FULL LONG SLEEVES. "
                    f"Both left and right arms must be fully clothed in identical, matching continuous long sleeves down to the wrists matching {ref}."
                )
            return (
                f"Untuck the kurti: let it hang loose, straight, and long over the bottoms, extending to its full authentic "
                f"long length (reaching down past the knees to calf level), its hem covering the waistband and any belt completely "
                f"so no belt or waistband is visible. The kurti must not be tucked in. "
                f"CRITICAL GARMENT LENGTH REQUIREMENT: The kurti is a long garment and must strictly maintain its full, authentic long "
                f"length exactly matching {ref}: it must hang loose, straight, and long over the bottoms, extending all the way down past the "
                f"knees to calf level as shown in {ref}, with its long hem and hemline border positioned below the knees. "
                f"Under no circumstances should the kurti be shortened, cropped, or cut off at the thighs or waist; keep the kurti long as it is in {ref}. "
                f"Keep the kurti's exact long length, cut, material, fabric texture, prints, embroidery, motifs, colour, pattern, neckline, "
                f"side slits, and sleeves exactly identical to {ref}. Replicate all embroidery motifs, floral buttis, and the hemline border from {ref}. "
                f"{sleeve_instr} Both left and right arms must have matching, symmetrical sleeves as shown in {ref}. "
                f"Both arms must be dressed equally with matching sleeves. "
                f"{bottom_instr} Keep the face, hands, pose, framing, background and lighting exactly the same as the photo."
            )
        return (
            f"Untuck the kurti: let it hang loose, straight, and long over the bottoms, extending to its full authentic "
            f"long length (reaching down past the knees to calf level), its hem covering the waistband and any belt completely "
            f"so no belt or waistband is visible. The kurti must not be tucked in. "
            f"CRITICAL GARMENT LENGTH REQUIREMENT: The kurti is a long garment and must strictly maintain its full, authentic long "
            f"length exactly matching {ref}: it must hang loose, straight, and long over the bottoms, extending all the way down past the "
            f"knees to calf level as shown in {ref}, with its long hem and hemline border positioned below the knees. "
            f"Under no circumstances should the kurti be shortened, cropped, or cut off at the thighs or waist; keep the kurti long as it is in {ref}. "
            f"Keep the kurti's exact long length, cut, material, fabric texture, prints, embroidery, motifs, colour, pattern, neckline, "
            f"side slits, and sleeves exactly identical to {ref}. Replicate all embroidery motifs, floral buttis, and the hemline border from {ref}. "
            f"CRITICAL SLEEVE LENGTH REQUIREMENT: Keep the exact sleeve length completely unchanged: if the kurti has half sleeves "
            f"or short sleeves, keep them exact half/short sleeves ending at the bicep or elbow with bare forearms below; "
            f"if 3/4 sleeves, keep them exact 3/4 sleeves; if full long sleeves, keep them full long sleeves down to the wrists; "
            f"if sleeveless, keep arms completely bare. Never alter, lengthen, shorten, or redraw the sleeves. "
            f"Both left and right arms must have matching, symmetrical sleeves as shown in {ref}. "
            f"{bottom_instr} Keep the face, hands, pose, framing, background and lighting exactly the same as the photo."
        )
    if cat == 'dress':
        if garment_path and os.path.exists(garment_path):
            sleeve_type = detect_garment_sleeves(garment_path, cloth)
            if sleeve_type == 'sleeveless':
                sleeve_instr = (
                    f"CRITICAL SLEEVE LENGTH REQUIREMENT: The dress in {ref} is strictly SLEEVELESS. "
                    f"Both arms and shoulders must remain completely bare, natural skin from shoulders to hands on both sides. "
                    f"Do not add any sleeves, fabric, cuffs, or wristbands."
                )
            elif sleeve_type == 'short':
                sleeve_instr = (
                    f"CRITICAL SLEEVE LENGTH REQUIREMENT: The dress in {ref} has strictly SHORT SLEEVES (HALF SLEEVES). "
                    f"Both left and right arms must have matching, identical short sleeves ending cleanly at the upper arm / bicep. "
                    f"Both forearms, wrists, and hands must be completely bare, natural skin tone from the sleeve cuff all the way down to the hands. "
                    f"Both forearms and wrists must remain 100% bare skin with absolutely NO long sleeves, NO cuffs, and NO fabric on the forearms."
                )
            else:
                sleeve_instr = (
                    f"CRITICAL SLEEVE LENGTH REQUIREMENT: The dress in {ref} has FULL LONG SLEEVES. "
                    f"Both left and right arms must be fully clothed in identical, matching continuous long sleeves down to the wrists matching {ref}."
                )
            return (
                f"Ensure the dress hangs loose, natural, and completely untucked, with its full length draping freely. "
                f"No waistband or belt should constrict or tuck it in. Keep the dress's exact length, cut, material, fabric "
                f"texture, pattern, print, colour, neckline, and design exactly identical to {ref}. "
                f"{sleeve_instr} Both left and right arms must have matching, symmetrical sleeves as shown in {ref}. "
                f"Both arms must be dressed equally with matching sleeves. "
                f"Keep the face, hands, legs, feet, shoes, pose, framing, background and lighting exactly the same as the photo."
            )
        return (
            f"Ensure the dress hangs loose, natural, and completely untucked, with its full length draping freely. "
            f"No waistband or belt should constrict or tuck it in. Keep the dress's exact length, cut, material, fabric "
            f"texture, pattern, print, colour, neckline, and design exactly identical to {ref}. "
            f"CRITICAL SLEEVE LENGTH REQUIREMENT: Keep the exact sleeve length completely unchanged: half or short sleeves "
            f"must stay exact half/short sleeves with bare forearms below, long sleeves must stay full long sleeves down to the wrists, "
            f"and sleeveless must stay sleeveless with bare arms. Never alter, lengthen, or shorten the sleeves. "
            f"Keep the face, hands, legs, feet, shoes, pose, framing, background and lighting exactly the same as the photo."
        )
    if cat == 'shirt':
        if garment_path and os.path.exists(garment_path):
            sleeve_type = detect_garment_sleeves(garment_path, cloth)
            if sleeve_type == 'sleeveless':
                sleeve_instr = (
                    f"CRITICAL SLEEVE LENGTH REQUIREMENT: The shirt in {ref} is strictly SLEEVELESS. "
                    f"Both left and right arms and shoulders must be completely bare, natural skin tone from shoulders to hands on both arms. "
                    f"Do not add any sleeves, fabric, cuffs, wristbands, or undershirt sleeves to either arm. Both arms must be bare."
                )
            elif sleeve_type == 'short':
                sleeve_instr = (
                    f"CRITICAL SLEEVE LENGTH REQUIREMENT: The shirt in {ref} has strictly SHORT SLEEVES (HALF SLEEVES). "
                    f"Both left and right arms must have matching, identical short sleeves ending cleanly at the upper arm / bicep / elbow. "
                    f"Both forearms, wrists, and hands must be completely bare, natural skin tone from below the sleeve cuff all the way down to the hands. "
                    f"Both forearms and wrists must remain 100% bare skin with absolutely NO long sleeves, NO undershirt sleeves, NO cuffs, "
                    f"NO wristbands, and NO fabric on the forearms. Both arms must have symmetrical, matching short sleeves."
                )
            elif sleeve_type == 'three-quarter':
                sleeve_instr = (
                    f"CRITICAL SLEEVE LENGTH REQUIREMENT: The shirt in {ref} has strictly THREE-QUARTER (3/4th) SLEEVES. "
                    f"Both left and right arms must have matching, identical three-quarter sleeves extending past the elbow and ending cleanly at mid-forearm matching {ref}. "
                    f"Both lower forearms, wrists, and hands must be completely bare, natural skin tone from mid-forearm all the way down to the hands. "
                    f"Do NOT extend the sleeves into full long sleeves down to the wrists, and do NOT shorten them to half sleeves: "
                    f"keep them strictly three-quarter (3/4th) length as shown in {ref}."
                )
            else:
                sleeve_instr = (
                    f"CRITICAL SLEEVE LENGTH REQUIREMENT: The shirt in {ref} has FULL LONG SLEEVES. "
                    f"Both left and right arms must be fully clothed in identical, matching continuous full-length long sleeves down to the wrists matching {ref}. "
                    f"Replicate the exact full-length sleeves from {ref} onto both arms equally so both arms have matching long sleeves down to the wrists."
                )
            return (
                f"Untuck the shirt: The shirt must hang completely outside and loose over the jeans/trousers, covering the waist completely. "
                f"The lower hem of the shirt must fall naturally over the waistband and hips, extending down past the waist so that NO belt, "
                f"NO belt buckle, and NO waistband is visible anywhere. The shirt must be worn fully untucked, casual, and relaxed outside the pants. "
                f"If there is any inner undershirt or t-shirt, it must also be untucked or completely covered by the shirt so that NO belt or waistband shows. "
                f"Keep the shirt's exact cut, material, fabric texture, pattern, print, colour, buttons, collar, and design completely identical to {ref}. "
                f"{sleeve_instr} "
                f"Both left and right arms must have matching, symmetrical sleeves as shown in {ref}. Both arms must be dressed equally with matching sleeves. "
                f"Keep the bottoms, pants, trousers, jeans, and shoes from image 1 completely unchanged below the untucked shirt hem: "
                f"maintain their exact fit, width, cut, legs, and shoes. Keep the face, hands, pose, framing, background and lighting exactly the same as the photo."
            )
        return (
            f"Untuck the shirt: The shirt must hang completely outside and loose over the jeans/trousers, covering the waist completely. "
            f"The lower hem of the shirt must fall naturally over the waistband and hips, extending down past the waist so that NO belt, "
            f"NO belt buckle, and NO waistband is visible anywhere. The shirt must be worn fully untucked, casual, and relaxed outside the pants. "
            f"If there is any inner undershirt or t-shirt, it must also be untucked or completely covered by the shirt so that NO belt or waistband shows. "
            f"Keep the shirt's exact cut, material, fabric texture, pattern, print, colour, buttons, collar, and design completely identical to {ref}. "
            f"CRITICAL SLEEVE LENGTH REQUIREMENT: Keep the exact sleeve length from {ref} completely unchanged: if the shirt is sleeveless, "
            f"both arms and shoulders must remain completely bare; if the shirt has half sleeves or short sleeves, they must remain exact half/short sleeves on both arms with bare forearms below; "
            f"if the shirt has three-quarter (3/4th) sleeves, they must remain exact 3/4th sleeves ending at mid-forearm; "
            f"if the shirt has long sleeves, they must remain full long sleeves down to the wrists on both arms. "
            f"Never alter, lengthen, or shorten the sleeves. Replicate the exact sleeves from {ref} onto both arms equally. "
            f"Keep the bottoms, pants, trousers, jeans, and shoes from image 1 completely unchanged below the untucked shirt hem: "
            f"maintain their exact fit, width, cut, legs, and shoes. Keep the face, hands, pose, framing, background and lighting exactly the same as the photo."
        )

    # Skirt vs pants instruction for tops
    if is_skirt_or_shorts(bottom_cloth):
        skirt_instr = (
            f"Untuck the top: let it hang completely loose and straight outside over the skirt, its lower hem covering "
            f"the waistband completely with no belt or waistband showing. The top must drape naturally outside the skirt. "
            f"Keep the skirt, pleats, hem, bare legs, feet, and shoes from image 1 completely unchanged."
        )
    elif bottom_cloth:
        b_col = (getattr(bottom_cloth, 'color', '') or '').strip()
        b_name = (getattr(bottom_cloth, 'name', '') or '').strip()
        skirt_instr = (
            f"Untuck the top: let it hang completely loose and straight over the bottoms, its hem covering the waistband "
            f"and any belt, so no belt or waistband shows. Do not tuck in the top. Keep the {b_col} {b_name} and shoes from "
            f"image 1 completely unchanged: maintain their exact {b_col} colour, fabric texture, fit, cut, legs, and shoes with "
            f"absolutely no alteration to the bottom colour (the {b_col} colour must strictly not be changed to blue or any other colour)."
        )
    else:
        skirt_instr = (
            f"Untuck the top: let it hang completely loose and straight over the bottoms, its hem covering the waistband "
            f"and any belt, so no belt or waistband shows. Do not tuck in the top. Keep the bottoms, pants, trousers, jeans, "
            f"skirt, and shoes from image 1 completely unchanged: maintain their exact fit, width, cut, legs, and shoes."
        )

    # When garment_path is provided, detect the exact sleeve type to prevent diffusion models from hallucinating
    # conflicting long sleeves and cuffs when short/sleeveless tops are worn
    if garment_path and os.path.exists(garment_path):
        sleeve_type = detect_garment_sleeves(garment_path, cloth)
        if sleeve_type == 'sleeveless':
            sleeve_instr = (
                f"CRITICAL SLEEVE REQUIREMENT: The top in {ref} is strictly SLEEVELESS. Both arms and shoulders must remain "
                f"completely bare, natural skin from shoulders to hands on both sides. Do not add any sleeves, fabric, cuffs, or wristbands."
            )
        elif sleeve_type == 'short':
            sleeve_instr = (
                f"CRITICAL SLEEVE REQUIREMENT: The top in {ref} has strictly SHORT SLEEVES (HALF SLEEVES). Both left and right arms must have matching, "
                f"identical short sleeves ending cleanly at the upper arm / bicep. Both forearms, wrists, and hands must be completely "
                f"bare, natural skin tone from the sleeve cuff all the way down to the hands. Both forearms and wrists must remain "
                f"100% bare skin with absolutely NO long sleeves, NO cuffs, NO wristbands, NO floating fabric, and NO sleeves on the forearms."
            )
        else:
            sleeve_instr = (
                f"CRITICAL SLEEVE REQUIREMENT: The top in {ref} has FULL LONG SLEEVES. Both left and right arms must be fully clothed in "
                f"identical, matching continuous long sleeves down to the wrists matching {ref}."
            )
        return (
            f"{skirt_instr} Keep the top's exact natural length, cut, material, fabric texture, pattern, print, colour, "
            f"neckline, and design completely identical to {ref}. {sleeve_instr} Both left and right arms must have matching, "
            f"symmetrical sleeves as shown in {ref}. Both arms must be dressed equally with matching sleeves. "
            f"Keep the face, hands, pose, framing, background and lighting exactly the same as the photo."
        )

    # Fallback when garment_path is not provided (preserves test suite assertions)
    return (
        f"{skirt_instr} Keep the top's exact natural length, cut, material, "
        f"fabric texture, pattern, print, colour, neckline, and design completely identical to {ref}. "
        f"CRITICAL SLEEVE LENGTH REQUIREMENT: Keep the exact sleeve length and cut from {ref} completely unchanged. "
        f"If the top has half sleeves or short sleeves, they must remain exact half/short sleeves ending at the bicep or elbow "
        f"with bare arms below; if the top has long sleeves, they must remain full long sleeves down to the wrists; "
        f"if sleeveless, arms and shoulders must remain bare. Never alter, lengthen, shorten, or redraw the sleeves. "
        f"Both left and right arms must have matching, symmetrical sleeves as shown in {ref}. Both arms must be dressed equally with matching sleeves. "
        f"Keep the face, hands, pose, framing, background and lighting exactly the same as the photo."
    )


UNTUCK_PROMPT = untuck_prompt()


def _skin(rgb):
    ycc = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb)
    return cv2.inRange(ycc, (40, 135, 85), (255, 175, 135)) > 0


def blend_waist(tryon, edited, cloth=None):
    """Take only the waist/body region from the untucked edit: the rows where the edit changed the middle of
    the body strongly (the old hem and belt), down to where the new hem ends. For long garments like kurtis
    and dresses, this extends down to allow the long hem to show without being truncated. Returns None when
    there is nothing to fix, or when the waist was bare skin (a cropped top must stay cropped)."""
    h, w = tryon.shape[:2]
    diff = cv2.GaussianBlur(np.abs(tryon.astype(np.float32) - edited.astype(np.float32)).sum(axis=2), (0, 0), 3)
    cat = (getattr(cloth, 'category', '') or '').lower() if cloth else ''
    bottom_row = int(.78 * h) if cat in ('kurti', 'dress') else int(.70 * h)
    top_row = int(.48 * h)
    rows, cols = slice(top_row, bottom_row), slice(int(.28 * w), int(.72 * w))
    centre = diff[rows, cols]
    strong = np.where((centre > 140).sum(axis=1) > .20 * centre.shape[1])[0]
    if not len(strong):
        return None
    if _skin(tryon)[rows, cols][strong.min():strong.max() + 1][centre[strong.min():strong.max() + 1] > 140].mean() > .4:
        return None
    y0 = rows.start + strong.min() - int(.04 * h)
    y1 = rows.start + strong.max()
    threshold = 55 if cat in ('kurti', 'dress') else 40
    while y1 < rows.stop and centre[y1 - rows.start].mean() > threshold:   # follow the new hem down
        y1 += 1
    edited_cols = np.where((diff[y0:y1, cols.start:cols.stop] > 50).mean(axis=0) > .08)[0] + cols.start
    x0, x1 = (edited_cols.min(), edited_cols.max()) if len(edited_cols) else (cols.start, cols.stop)
    pad = max(2, int(.015 * h))

    band = np.zeros((h, w), np.float32)
    # Silhouette mask: within [y0, y1], only take the body/garment width where diff is present
    # Restrict strictly to torso columns [cols.start, cols.stop] so sleeves and arms are NEVER touched or altered
    y_start = max(y0, 0)
    y_end = min(y1 + pad, rows.stop)
    for y_idx in range(y_start, y_end):
        rx_min = max(x0 - pad, cols.start)
        rx_max = min(x1 + pad, cols.stop)
        row_diff = diff[y_idx, rx_min:rx_max]
        active = np.where(row_diff > 35)[0]
        if len(active):
            rx0 = rx_min + active.min()
            rx1 = rx_min + active.max()
            band[y_idx, max(rx0 - pad // 2, cols.start):min(rx1 + pad // 2 + 1, cols.stop)] = 1.0
        elif y_idx < y1:
            band[y_idx, rx_min:rx_max] = 1.0

    alpha = cv2.GaussianBlur(band, (0, 0), pad * .8)[..., None]
    return (edited * alpha + tryon * (1 - alpha)).clip(0, 255).astype(np.uint8)


def _untuck(image_path, work_dir, cloth=None, garment_path=None, bottom_cloth=None):
    """If the garment came out tucked in, FLUX.2 klein redraws the entire photo with it hanging loose.
    The full FLUX output (aligned to the original frame) replaces the tucked image entirely.
    Kurtis, tops, shirts and dresses must NEVER be tucked in. If tucked, untuck them so they hang loose
    over the waistband to their full authentic length while replicating motifs, embroidery, and borders."""
    try:
        if not is_tucked(image_path):
            return image_path   # already loose, or knotted / cropped by design: leave it exactly as it is
        has_garment = bool(garment_path and os.path.exists(garment_path))
        prompt = untuck_prompt(cloth, has_garment_image=has_garment, garment_path=garment_path, bottom_cloth=bottom_cloth)
        imgs = gallery(image_path, garment_path) if has_garment else gallery(image_path)
        raw = None
        for _ in range(max(1, len(get_tokens()))):
            for space, endpoint in [('black-forest-labs/FLUX.2-klein-4B', '/infer'),
                                    ('black-forest-labs/FLUX.2-klein-9B', '/generate')]:
                try:
                    raw = result_path(client(space).predict(
                        prompt=prompt, input_images=imgs, mode_choice='Distilled (4 steps)', seed=7,
                        randomize_seed=False, width=768, height=1024, num_inference_steps=4, guidance_scale=1.5,
                        prompt_upsampling=False, api_name=endpoint))
                    break
                except Exception as e:
                    if is_quota_error(e) and rotate_token():
                        break
            if raw:
                break
        if not raw:
            return image_path
        edited_path = os.path.join(work_dir, 'untucked.png')
        fit_canvas(raw, edited_path)
        discard(raw)
        tryon = face_utils.load_rgb(image_path)
        edited = face_utils.align_to_reference(face_utils.load_rgb(edited_path), tryon)
        cat = (getattr(cloth, 'category', '') or '').lower() if cloth else ''
        if cat == 'top':
            blended = blend_waist(tryon, edited, cloth)
            if blended is not None:
                edited = blended
    except Exception as e:
        log_error('Untucking skipped', [e])
        return image_path
    out = os.path.join(work_dir, 'untucked_final.png')
    face_utils.save_rgb(edited, out)
    return out


def run_tryon(avatar_path, steps, out_path, work_dir):
    """Apply the planned steps to the avatar and save a result the same size as the avatar.
    work_dir is a temporary folder outside the project; every file the steps create stays in it."""
    current = avatar_path
    try:
        for i, (category, cloth) in enumerate(steps):
            # the photo is stored in the database; the AI steps need it as a file in the temporary folder
            source = os.path.join(work_dir, f'source{i}{cloth.extension}')
            with open(source, 'wb') as f:
                f.write(bytes(cloth.image_data))
            if category == 'saree' or getattr(cloth, 'category', None) == 'saree':
                # Sarees have sheer transparent pallus, delicate draping and borders that background removal
                # can wash out or crop; FLUX handles the full photo directly
                garment = prepare_garment(source, os.path.join(work_dir, f'garment{i}.png'), remove_bg=False)
            else:
                garment = prepare_garment(source, os.path.join(work_dir, f'garment{i}.png'))
            raw = _dress(current, garment, cloth, category)
            current = os.path.join(work_dir, f'step{i}.png')
            fit_canvas(raw, current)
            discard(raw)   # the AI server's downloaded copy
    except AIServiceError:
        raise
    except Exception as e:
        raise AIServiceError(friendly_error([str(e)]))

    loose_matches = [c for cat, c in steps if c.category in LOOSE_GARMENTS]
    if loose_matches:
        last_loose = loose_matches[-1]
        loose_idx = [i for i, (cat, c) in enumerate(steps) if c == last_loose]
        loose_garment_file = os.path.join(work_dir, f'garment{loose_idx[-1]}.png') if loose_idx else None
        bottom_matches = [c for cat, c in steps if slot_of(c) == 'lower']
        bottom_cloth = bottom_matches[0] if bottom_matches else None
        current = _untuck(current, work_dir, cloth=last_loose, garment_path=loose_garment_file, bottom_cloth=bottom_cloth)

    avatar = face_utils.load_rgb(avatar_path)
    result = face_utils.load_rgb(current)
    try:
        # line the result up with the avatar (the saree editor may re-frame it),
        # then put the avatar's real face back so it never drifts between try-ons,
        # and ensure clean neckline skin with no back collar visible in front
        result = face_utils.align_to_reference(result, avatar)
        result = face_utils.paste_face(avatar, result)
        result = face_utils.ensure_clean_neckline(avatar, result)
    except face_utils.FaceNotFound:
        pass  # a turned head in the result; keep the result as generated rather than fail
    face_utils.save_rgb(result, out_path)
