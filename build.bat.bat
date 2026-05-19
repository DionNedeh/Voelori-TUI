@echo off
set PYTHON_EXE="C:\Users\mat76\AppData\Local\Python\pythoncore-3.14-64\python.exe"

echo Cleaning old build files...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist Voelori.spec del Voelori.spec

echo Installing all Voelori TUI dependencies in the correct environment...
%PYTHON_EXE% -m pip install pyinstaller textual llama_cpp_python PyMuPDF pypdf python-docx faster-whisper sounddevice soundfile numpy Pillow beautifulsoup4 psutil

echo.
echo Building Voelori TUI Executable...
echo This will take a few minutes due to the heavy AI libraries.
:: Note: Removed --onefile to make it a folder build for Inno Setup (Instant App Launch!)
%PYTHON_EXE% -m PyInstaller --noconfirm --console ^
  --collect-all llama_cpp ^
  --collect-all textual ^
  --collect-all fitz ^
  --collect-all docx ^
  --collect-all faster_whisper ^
  --collect-all sounddevice ^
  --icon "C:\Users\mat76\OneDrive\Documents\Voelori\V\Voelori_Ico.ico" ^
  --name "Voelori" ^
  main.py

echo.
echo Build Complete! Your files are in the "dist\Voelori" folder.
pause
