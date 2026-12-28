# Starts Muse Glimmer 1.5 (3-bit) as an OpenAI-compatible server.
#   start-server.ps1           reachable from this PC only (API key required)
#   start-server.ps1 -Network  reachable from the local network too (API key required)
param(
    [switch]$Network,
    [int]$Context = 32768,   # lower this if the GPU runs out of memory
    [int]$Port = 8080,
    [ValidateSet('low','medium','high','xhigh')]
    [string]$Effort = 'low'  # how long the model thinks before answering
)

$root = $PSScriptRoot
$bindTo = if ($Network) { '0.0.0.0' } else { '127.0.0.1' }

$serverArgs = @(
    '--model', "$root\models\Muse-Glimmer-1.5-30B-UD-Q3_K_XL.gguf",
    '--mmproj', "$root\models\mmproj-Muse-Glimmer-1.5-30B-Q8_0.gguf",
    '--no-mmproj-offload',               # image support stays in system RAM
    '--alias', 'muse-glimmer-1.5',
    '--host', $bindTo,
    '--port', $Port,
    '--api-key-file', "$root\api-key.txt",
    '-ngl', '99',                        # whole model on the GPU
    '-c', $Context,
    '-np', '1',                          # one request at a time
    '-ctk', 'q8_0', '-ctv', 'q8_0',
    '-fa', 'on',
    '--cache-ram', '2048',               # cap prompt cache in system RAM (MiB)
    '--reasoning-effort', $Effort,       # default; clients can override per request
    '--jinja',
    '--temp', '1.0', '--top-p', '0.95', '--top-k', '64', '--min-p', '0'
)

Write-Host "Chat page on this PC: http://localhost:$Port  (key is in $root\api-key.txt)"
Write-Host 'Press Ctrl+C or close this window to stop the server and free the GPU.'
& "$root\llama.cpp\llama-server.exe" @serverArgs
