"""
Keeps the user's real face on the avatar and on every try-on result.

The AI models only draw the body. Afterwards the face pixels from the user's own
photo are aligned (eyes, nose, mouth) and blended onto the generated image, so the
face that appears is the photographed one, not an AI re-drawing of it.
"""
import os
import cv2
import numpy as np
from PIL import Image, ImageOps

try:
    cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
except AttributeError:
    pass

MODEL_PATH = os.path.join(os.path.dirname(__file__), 'ml_models', 'face_detection_yunet_2023mar.onnx')
DETECT_MAX_SIDE = 1024


class FaceNotFound(Exception):
    pass


def load_rgb(path):
    """Open an image the right way up (phone photos carry an EXIF rotation)."""
    return np.array(ImageOps.exif_transpose(Image.open(path)).convert('RGB'))


def detect_face(rgb):
    """Return (box, landmarks) of the largest face. Landmarks are 5 points:
    right eye, left eye, nose tip, right mouth corner, left mouth corner."""
    h, w = rgb.shape[:2]
    scale = min(1.0, DETECT_MAX_SIDE / max(h, w))
    small = cv2.resize(rgb, (int(w * scale), int(h * scale))) if scale < 1 else rgb
    bgr = cv2.cvtColor(small, cv2.COLOR_RGB2BGR)

    detector = cv2.FaceDetectorYN.create(MODEL_PATH, '', (bgr.shape[1], bgr.shape[0]), 0.6, 0.3, 50)
    _, faces = detector.detect(bgr)
    if faces is None or len(faces) == 0:
        raise FaceNotFound('No face found in the image.')

    face = max(faces, key=lambda f: f[2] * f[3]) / scale
    box = face[0:4]
    landmarks = face[4:14].reshape(5, 2)
    return box, landmarks


def _face_mask(shape, box, landmarks):
    """Soft oval from just above the eyebrows to the chin jawline, cheek to cheek. It stops below the
    hairline and at the chin tip, so it never lands on the body image's hair or neck."""
    h, w = shape[:2]
    eyes_mid = landmarks[:2].mean(axis=0)
    mouth_mid = landmarks[3:5].mean(axis=0)
    eye_dist = np.linalg.norm(landmarks[0] - landmarks[1])
    eye_to_mouth = max(np.linalg.norm(mouth_mid - eyes_mid), 1.0)
    down = (mouth_mid - eyes_mid) / eye_to_mouth
    angle = np.degrees(np.arctan2(landmarks[1][1] - landmarks[0][1], landmarks[1][0] - landmarks[0][0]))

    above_eyes, below_mouth = eye_dist * 0.45, eye_dist * 0.58
    half_height = (above_eyes + eye_to_mouth + below_mouth) / 2
    center = eyes_mid + down * (half_height - above_eyes)
    axes = (eye_dist * 0.95, half_height)

    mask = np.zeros((h, w), np.float32)
    cv2.ellipse(mask, (int(center[0]), int(center[1])), (int(axes[0]), int(axes[1])), angle, 0, 360, 1.0, -1)
    feather = max(3, int(eye_dist * 0.25)) | 1
    mask = cv2.GaussianBlur(mask, (feather * 2 + 1, feather * 2 + 1), 0)
    return mask[..., None]


def paste_face(source_rgb, target_rgb, source_face=None, target_face=None):
    """Align the face from source onto target and blend it in. Returns a new RGB array.
    Stops cleanly at the chin jawline, keeping the AI model's native neck and collarline."""
    src_box, src_pts = source_face or detect_face(source_rgb)
    dst_box, dst_pts = target_face or detect_face(target_rgb)

    matrix, _ = cv2.estimateAffinePartial2D(src_pts.astype(np.float32), dst_pts.astype(np.float32), method=cv2.LMEDS)
    if matrix is None:
        raise FaceNotFound('Could not line up the face.')

    th, tw = target_rgb.shape[:2]
    # INTER_AREA keeps the photo's detail when it is shrunk down to the avatar's face size
    warped = cv2.warpAffine(source_rgb, matrix, (tw, th), flags=cv2.INTER_AREA, borderMode=cv2.BORDER_REFLECT)
    mask = _face_mask(target_rgb.shape, dst_box, dst_pts)
    blended = warped.astype(np.float32) * mask + target_rgb.astype(np.float32) * (1 - mask)
    return np.clip(blended, 0, 255).astype(np.uint8)


def skin_tone(rgb, landmarks):
    """Median Lab colour of the cheeks (under each eye), away from hair, brows and lips."""
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    eyes_mid = landmarks[:2].mean(axis=0)
    mouth_mid = landmarks[3:5].mean(axis=0)
    eye_dist = np.linalg.norm(landmarks[0] - landmarks[1])
    cheek_y = int((eyes_mid[1] + mouth_mid[1]) / 2)
    mask = np.zeros(rgb.shape[:2], np.uint8)
    for eye in landmarks[:2]:
        cv2.ellipse(mask, (int(eye[0]), cheek_y), (max(1, int(eye_dist * 0.22)), max(1, int(eye_dist * 0.18))), 0, 0, 360, 1, -1)
    return np.median(lab[mask > 0], axis=0)


def match_skin_tone(body_rgb, body_tone, target_tone, threshold=22.0):
    """Shift the body image's visible skin (arms, neck, face) to the user's skin tone, keeping its
    shading and texture. Only pixels close to the body's own skin colour are touched."""
    lab = cv2.cvtColor(body_rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    distance = np.sqrt(((lab[..., 1:] - body_tone[1:]) ** 2).sum(axis=-1) + ((lab[..., 0] - body_tone[0]) * 0.35) ** 2)
    mask = np.clip((threshold - distance) / (threshold * 0.4), 0, 1).astype(np.float32)
    mask = cv2.GaussianBlur(cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)), (7, 7), 0)
    lab += (target_tone - body_tone) * mask[..., None]
    return cv2.cvtColor(np.clip(lab, 0, 255).astype(np.uint8), cv2.COLOR_LAB2RGB)


def align_to_reference(image_rgb, reference_rgb):
    """Shift/scale image_rgb so its face sits exactly where it does in reference_rgb.
    Used when an editing model re-frames the picture, so the try-on result keeps the
    same size and proportions as the avatar beside it."""
    _, img_pts = detect_face(image_rgb)
    _, ref_pts = detect_face(reference_rgb)
    matrix, _ = cv2.estimateAffinePartial2D(img_pts.astype(np.float32), ref_pts.astype(np.float32), method=cv2.LMEDS)
    if matrix is None:
        return image_rgb
    scale = float(np.hypot(matrix[0, 0], matrix[1, 0]))
    shift = float(np.hypot(matrix[0, 2], matrix[1, 2]))
    if not 0.75 < scale < 1.33:
        return image_rgb  # a bad face match; leave the picture alone rather than distort it
    if abs(scale - 1) < 0.03 and shift < 6:
        return image_rgb  # already lined up
    rh, rw = reference_rgb.shape[:2]
    return cv2.warpAffine(image_rgb, matrix, (rw, rh), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def save_rgb(rgb, path):
    Image.fromarray(rgb).save(path, 'PNG')


def ensure_clean_neckline(avatar_rgb, tryon_rgb):
    """Ensures tops, kurtis, and dresses wear properly through the neck:
    the back neckline of the garment must not be visible across the front of the throat.
    If a floating back-collar band is detected across the throat with skin below it,
    or if the neck opening has double-neckline artifacts, restores clean, natural skin
    connecting from the chin down to the garment's front neckline."""
    try:
        box_t, lms_t = detect_face(tryon_rgb)
    except FaceNotFound:
        return tryon_rgb

    eye_dist = np.linalg.norm(lms_t[0] - lms_t[1])
    mouth_mid = lms_t[3:5].mean(axis=0)
    eyes_mid = lms_t[:2].mean(axis=0)
    down = (mouth_mid - eyes_mid) / max(np.linalg.norm(mouth_mid - eyes_mid), 1e-6)
    normal = np.array([-down[1], down[0]])
    chin = mouth_mid + down * (eye_dist * 0.65)

    try:
        box_a, lms_a = detect_face(avatar_rgb)
        skin_lab = skin_tone(avatar_rgb, lms_a)
    except Exception:
        skin_lab = skin_tone(tryon_rgb, lms_t)

    lab_t = cv2.cvtColor(tryon_rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    h, w = tryon_rgb.shape[:2]

    # Sample along the neck centerline from chin down to chest (up to 3.0 * eye_dist)
    max_d = int(eye_dist * 3.0)
    step = 2
    d_vals = list(range(0, max_d, step))
    is_skin = []

    for d in d_vals:
        pt = chin + down * d
        samples = []
        for s in np.linspace(-eye_dist * 0.22, eye_dist * 0.22, 5):
            spt = pt + normal * s
            iy, ix = int(round(spt[1])), int(round(spt[0]))
            if 0 <= iy < h and 0 <= ix < w:
                samples.append(lab_t[iy, ix])
        if not samples:
            is_skin.append(False)
            continue
        mean_lab = np.mean(samples, axis=0)
        dist = np.linalg.norm(mean_lab - skin_lab)
        is_skin.append(bool(dist < 22 and mean_lab[0] > 38))

    skin_indices = [i for i, s in enumerate(is_skin) if s]
    if not skin_indices:
        return tryon_rgb

    first_skin = min(skin_indices)
    last_skin = max(skin_indices)

    # Floating collar: non-skin gap(s) above valid skin lower down on the chest
    gaps = [i for i in range(first_skin, last_skin) if not is_skin[i]]
    if not gaps:
        return tryon_rgb

    gap_d_min = max(0, d_vals[min(gaps)] - 3)
    gap_d_max = min(max_d, d_vals[max(gaps)] + 3)

    try:
        aligned_avatar = align_to_reference(avatar_rgb, tryon_rgb)
    except Exception:
        aligned_avatar = avatar_rgb

    lab_a = cv2.cvtColor(aligned_avatar, cv2.COLOR_RGB2LAB).astype(np.float32)
    result = tryon_rgb.copy()

    inpaint_mask = np.zeros((h, w), np.uint8)
    avatar_mask = np.zeros((h, w), np.float32)

    neck_half_w = eye_dist * 0.52
    for d in range(gap_d_min, gap_d_max + 1):
        pt = chin + down * d
        w_factor = 0.95 + 0.15 * (d / max(max_d, 1))
        cur_w = neck_half_w * w_factor
        for s in np.linspace(-cur_w, cur_w, max(3, int(cur_w * 2))):
            spt = pt + normal * s
            iy, ix = int(round(spt[1])), int(round(spt[0]))
            if 0 <= iy < h and 0 <= ix < w:
                dist_a = np.linalg.norm(lab_a[iy, ix] - skin_lab)
                if dist_a < 30 and lab_a[iy, ix, 0] > 38:
                    avatar_mask[iy, ix] = 1.0
                else:
                    inpaint_mask[iy, ix] = 255

    if avatar_mask.any():
        feather = max(3, int(eye_dist * 0.18)) | 1
        a_mask = cv2.GaussianBlur(avatar_mask, (feather * 2 + 1, feather * 2 + 1), 0)[..., None]
        result = (aligned_avatar.astype(np.float32) * a_mask + result.astype(np.float32) * (1.0 - a_mask)).clip(0, 255).astype(np.uint8)

    if inpaint_mask.any():
        dilated = cv2.dilate(inpaint_mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
        bgr = cv2.cvtColor(result, cv2.COLOR_RGB2BGR)
        inpainted = cv2.inpaint(bgr, dilated, 5, cv2.INPAINT_TELEA)
        result = cv2.cvtColor(inpainted, cv2.COLOR_BGR2RGB)

    return result
