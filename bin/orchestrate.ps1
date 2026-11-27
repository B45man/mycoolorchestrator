#Requires -Version 7
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
uv run --no-project --quiet python "{{HOME}}/orchestrate.py" @args
exit $LASTEXITCODE
