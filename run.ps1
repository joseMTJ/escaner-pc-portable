Set-Location $PSScriptRoot
python -m app.server --port $(if ($args[0]) { $args[0] } else { 8080 })
