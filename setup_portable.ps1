$ErrorActionPreference = "Stop"
$pythonVersion = "3.12.8"
$zipName = "python-$pythonVersion-embed-amd64.zip"
$zipUrl = "https://www.python.org/ftp/python/$pythonVersion/$zipName"
$embedDir = "$PSScriptRoot\python-embedded"
$zipPath = "$PSScriptRoot\$zipName"
$getPipUrl = "https://bootstrap.pypa.io/get-pip.py"
$getPipPath = "$PSScriptRoot\get-pip.py"

Write-Host "1. Descargando Python Embedded ($pythonVersion)..."
Invoke-WebRequest -Uri $zipUrl -OutFile $zipPath

Write-Host "2. Extrayendo Python en $embedDir..."
if (Test-Path $embedDir) { Remove-Item -Recurse -Force $embedDir }
Expand-Archive -Path $zipPath -DestinationPath $embedDir

Write-Host "3. Habilitando 'import site' en el archivo .pth..."
$pthFile = Get-ChildItem -Path $embedDir -Filter "python*_pth" | Select-Object -First 1
if ($pthFile) {
    $content = Get-Content $pthFile.FullName
    $newContent = @($content -replace "#import site", "import site")
    # La carpeta del proyecto debe estar en sys.path para "import app".
    if ($newContent -notcontains "..") { $newContent += ".." }
    Set-Content -Path $pthFile.FullName -Value $newContent
} else {
    Write-Warning "No se encontró el archivo .pth, es posible que debas habilitarlo manualmente."
}

Write-Host "4. Descargando get-pip.py..."
Invoke-WebRequest -Uri $getPipUrl -OutFile $getPipPath

Write-Host "5. Instalando pip..."
& "$embedDir\python.exe" $getPipPath --no-warn-script-location

Write-Host "6. Instalando dependencias de requirements.txt..."
& "$embedDir\python.exe" -m pip install --no-warn-script-location -r "$PSScriptRoot\requirements.txt"

Write-Host "7. Limpiando archivos temporales..."
Remove-Item -Force $zipPath
Remove-Item -Force $getPipPath

Write-Host "¡Listo! El proyecto ahora es completamente portable."
Write-Host "Puedes usar iniciar.bat para ejecutarlo."
