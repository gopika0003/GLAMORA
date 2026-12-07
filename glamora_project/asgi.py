"""
ASGI config for glamora_project project.

It exposes the ASGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/5.2/howto/deployment/asgi/
"""

import os
import sys

_venv_site = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'venv', 'Lib', 'site-packages')
if os.path.isdir(_venv_site) and _venv_site not in sys.path:
    sys.path.append(_venv_site)

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'glamora_project.settings')

application = get_asgi_application()
