@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist "autoclicker.py" (
    echo HATA: autoclicker.py bu dosyanin yaninda olmali.
    pause
    exit /b 1
)
if not exist "Logos\mouse.png" (
    echo HATA: Logos klasoru ^(mouse.png, mouse.ico^) bu dosyanin yaninda olmali.
    pause
    exit /b 1
)

rem --- Temiz bir ortam: exe'ye sadece gerekli paketler girer (en hafif sonuc) ---
if not exist ".buildenv\Scripts\activate.bat" (
    python -m venv .buildenv
    if errorlevel 1 (
        echo HATA: Python bulunamadi. python.org'dan kurup "Add to PATH" secin.
        pause
        exit /b 1
    )
)
call ".buildenv\Scripts\activate.bat"
python -m pip install --upgrade pip pyinstaller customtkinter pillow pynput pystray
if errorlevel 1 (
    echo HATA: paketler kurulamadi.
    pause
    exit /b 1
)

rem --- onedir: acilista dosya cikarma yok = en hizli baslangic ---
rem --- noupx : sikistirma acma suresi yok ---
pyinstaller --noconfirm --clean --onedir --windowed --noupx ^
  --name "QuickTab" ^
  --icon "Logos\mouse.ico" ^
  --collect-data customtkinter ^
  --hidden-import pynput.keyboard._win32 ^
  --hidden-import pynput.mouse._win32 ^
  --hidden-import pystray._win32 ^
  autoclicker.py
if errorlevel 1 (
    echo HATA: exe olusturulamadi.
    pause
    exit /b 1
)

rem --- Resimler exe'nin yanindaki Logos klasorunden okunur ---
xcopy "Logos" "dist\QuickTab\Logos\" /E /I /Y >nul

echo.
echo TAMAM: dist\QuickTab\QuickTab.exe
echo Tasirken dist\QuickTab klasorunun TAMAMINI tasiyin.
pause
