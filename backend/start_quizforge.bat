@echo off
rem Double-click to start Quizzz. Keep this window open while you use the site.
cd /d "%~dp0"
for %%V in (venv .venv ..\venv ..\.venv) do (
  if exist "%%V\Scripts\activate.bat" (
    call "%%V\Scripts\activate.bat"
    goto run
  )
)
:run
python serve.py
echo.
echo Quizzz has stopped. Read any message above, then press a key to close.
pause >nul
