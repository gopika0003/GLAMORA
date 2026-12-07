@echo off
title Glamora AI Wardrobe
echo ========================================================
echo               Glamora AI Wardrobe
echo ========================================================
echo.
cd /d "%~dp0"
if exist "venv\Scripts\activate.bat" (
    call venv\Scripts\activate.bat
)
echo Starting Django development server at http://127.0.0.1:8000/ ...
python manage.py runserver 127.0.0.1:8000
pause
