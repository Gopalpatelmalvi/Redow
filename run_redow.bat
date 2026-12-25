@echo off
cd /d "%~dp0"
set "MARK=%LOCALAPPDATA%\Redow\pillow.tried"
where python >nul 2>nul && if not exist "%MARK%" call :pillow_once
if not "%~1"=="" goto run
where pyw >nul 2>nul && (start "" pyw -3 "%~dp0redow.py" & exit /b 0)
:run
where python >nul 2>nul || (echo Python 3 was not found. Install it from python.org and tick "Add python.exe to PATH". & pause & exit /b 1)
python "%~dp0redow.py" %*
if errorlevel 1 pause
exit /b 0

:pillow_once
rem Tries once to add Pillow (needed only for JPG and WEBP previews). Never asks again after that.
python -c "import PIL" >nul 2>nul && goto :eof
if not exist "%LOCALAPPDATA%\Redow" mkdir "%LOCALAPPDATA%\Redow"
echo Adding picture preview support (Pillow), one time only ...
python -m pip install --quiet --disable-pip-version-check pillow >nul 2>nul
echo tried > "%MARK%"
goto :eof
