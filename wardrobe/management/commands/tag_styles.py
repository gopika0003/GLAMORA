"""Adds the style and pattern tags (used by the Mix & Match rating) to clothes uploaded before
those tags existed. New uploads are tagged automatically. Run: python manage.py tag_styles"""
import time

from django.core.management.base import BaseCommand

from wardrobe import private_media
from wardrobe.ai_utils import analyze_cloth
from wardrobe.models import Cloth


PAUSE = 8   # seconds between photos: Groq's free plan allows about 8,000 tokens a minute, roughly 6 photos


class Command(BaseCommand):
    help = 'Tag the style and pattern of clothes that do not have them yet (uses the Groq vision AI).'

    def handle(self, *args, **options):
        todo = Cloth.objects.filter(style='') | Cloth.objects.filter(pattern='')
        todo = todo.exclude(image_data=b'').order_by('id')
        total = todo.count()
        done = 0
        for cloth in todo:
            tags = None
            for attempt in range(3):
                with private_media.workspace() as tmp:
                    path = private_media.write_temp(tmp, f'item{cloth.extension}', cloth.image_data)
                    try:
                        tags = analyze_cloth(path, [cloth.category or 'top'])
                        break
                    except Exception as e:
                        if e.__class__.__name__ != 'RateLimitError':
                            self.stdout.write(f'  item {cloth.id}: skipped ({e.__class__.__name__})')
                            break
                        if 'per day' in str(e):
                            self.stdout.write(self.style.WARNING(
                                "Groq's free daily limit is used up for now. Run this command again later "
                                "to tag the rest; items without tags are still rated from their category."))
                            self.stdout.write(self.style.SUCCESS(f'Tagged {done} of {total} items.'))
                            return
                        time.sleep(30)   # the per-minute limit: wait and try the same item again
            if tags is None:
                continue
            # these items are already in the wardrobe, so only the two new tags are taken
            cloth.style = cloth.style or tags['style']
            cloth.pattern = cloth.pattern or tags['pattern']
            cloth.save(update_fields=['style', 'pattern'])
            done += 1
            self.stdout.write(f'  item {cloth.id}: {cloth.name} -> {cloth.style}, {cloth.pattern}')
            self.stdout.flush()
            time.sleep(PAUSE)   # stay inside Groq's per-minute allowance
        self.stdout.write(self.style.SUCCESS(f'Tagged {done} of {total} items.'))
