@echo off
setlocal
cd /d "%~dp0"
echo Checking ORAS with Blender in background mode. No game files are required.
echo ORAS tests > ORAS-test.log
for %%S in (export import material lighting smd font) do (
    echo Running %%S tests...
    blender.exe --background -t 3 --factory-startup --disable-autoexec --python-exit-code 1 --python "tests\test_%%S.py" >> ORAS-test.log 2>&1
    if errorlevel 1 goto failure
)
echo All six suites passed. See ORAS-test.log for details.
pause
exit /b 0
:failure
echo A test failed. Please check ORAS-test.log.
pause
exit /b 1
