@echo off
rem AXAR ONE - real logins on this computer (simulated payments only).
rem First start: open the address shown below and follow the setup screen.
rem Listens on 127.0.0.1 only. Close this window to stop the server.
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Virtual environment missing - creating it...
  py -3 -m venv .venv || goto :error
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :error
)

rem The server key encrypts authenticator keys and peppers PINs. It is created
rem once, kept next to the database in .axar-local\ and never committed.
if not exist ".axar-local" mkdir ".axar-local"
if not exist ".axar-local\secret.key" (
  ".venv\Scripts\python.exe" -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())" > ".axar-local\secret.key" || goto :error
)
set /p AXAR_POS_SECRET_KEY=<".axar-local\secret.key"
set AXAR_POS_DATABASE_URL=sqlite:///./.axar-local/axar.db
set AXAR_POS_INPROCESS_WORKER=1
set AXAR_POS_SETUP_CODE_FILE=%~dp0.axar-local\setup-code.txt
set AXAR_POS_DEMO_IDENTITY=
set AXAR_POS_SEED_DEMO=

start "" /b cmd /c "timeout /t 4 /nobreak >nul & start "" http://127.0.0.1:8000/"

echo.
echo AXAR ONE at http://127.0.0.1:8000/
echo   first start: /setup/ asks for the setup code printed below
echo   office: http://127.0.0.1:8000/office/    till: http://127.0.0.1:8000/one/
echo.
".venv\Scripts\python.exe" -m uvicorn axar_pos.main:app --host 127.0.0.1 --port 8000
goto :eof

:error
echo Setup failed.
pause
