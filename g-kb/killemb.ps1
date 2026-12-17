# Evidence only: stop the embedding model process (alias qwen3-embedding-06b) only.
Get-CimInstance Win32_Process -Filter "Name='funds-trace-llama-server.exe'" | Where-Object { $_.CommandLine -match 'qwen3-embedding-06b' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force; "stopped $($_.ProcessId) at $((Get-Date).ToUniversalTime().ToString('HH:mm:ss'))Z" }
