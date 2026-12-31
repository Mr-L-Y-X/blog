@echo off
rem Batch optimize all block_XX\splats.ply in this folder (run next to splat_opt.py).
rem Outputs per block: splats_sh0.ply (SH degree 0) and splats_sh0_op05.ply (SH 0 + opacity prune).
setlocal enabledelayedexpansion
pushd "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

set COUNT=0
for /d %%D in (block_*) do (
    if exist "%%D\splats.ply" (
        echo.
        echo ===== %%D =====
        echo   [1/2] SH degree 0 -^> %%D\splats_sh0.ply
        python splat_opt.py "%%D\splats.ply" -o "%%D\splats_sh0.ply" --sh-degree 0
        if errorlevel 1 goto :fail
        echo   [2/2] SH degree 0 + opacity^<0.05 -^> %%D\splats_sh0_op05.ply
        python splat_opt.py "%%D\splats.ply" -o "%%D\splats_sh0_op05.ply" --sh-degree 0 --min-opacity 0.05
        if errorlevel 1 goto :fail
        set /a COUNT+=1
    ) else (
        echo [SKIP] %%D\splats.ply not found
    )
)

echo.
echo ===== ALL DONE: !COUNT! block^(s^) processed =====
popd
exit /b 0

:fail
echo.
echo [FAILED] splat_opt.py returned an error on the block above, aborted.
popd
exit /b 1
