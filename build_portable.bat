@echo off
REM Jalankan sekali di PC Windows yang sudah terinstal Python 3.10+
REM Pastikan icon_source.png, make_icon.py, app.py berada di folder yang sama.
python -m pip install -r requirements.txt
python make_icon.py
python -m PyInstaller --onefile --windowed --name EV_Elevation_Profiler ^
  --icon icon.ico --add-data "icon.ico;." app.py
echo.
echo Selesai. File portable ada di folder dist\EV_Elevation_Profiler.exe
pause
