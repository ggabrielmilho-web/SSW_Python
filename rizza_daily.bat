@echo off
echo ========================================
echo RIZZA - IMPORTACAO DIARIA
echo %date% %time%
echo ========================================

echo [1/4] Relatorio 073...
python "C:\Phyton-Projetos\Rizza\ssw_relatorio 073.py"
if %errorlevel% neq 0 ( echo ERRO no relatorio 073 & exit /b 1 )

echo [2/4] Relatorio 455...
python "C:\Phyton-Projetos\Rizza\ssw_relatorio 455.py"
if %errorlevel% neq 0 ( echo ERRO no relatorio 455 & exit /b 1 )

echo [3/4] Relatorio 477...
python "C:\Phyton-Projetos\Rizza\ssw_relatorio 477.py"
if %errorlevel% neq 0 ( echo ERRO no relatorio 477 & exit /b 1 )

echo [4/4] Relatorio 916...
python "C:\Phyton-Projetos\Rizza\ssw_relatorio_916.py"
if %errorlevel% neq 0 ( echo ERRO no relatorio 916 & exit /b 1 )

echo ========================================
echo CONCLUIDO COM SUCESSO - %time%
echo ========================================
