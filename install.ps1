param()

$source = if ($env:GITMORTEM_PIP_SOURCE) {
    $env:GITMORTEM_PIP_SOURCE
} else {
    "git+https://github.com/lekhanpro/gitmortem.git"
}

function Get-PythonCommand {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        return @("py", "-3")
    }
    if (Get-Command python -ErrorAction SilentlyContinue) {
        return @("python")
    }
    throw "gitmortem install failed: Python 3.10+ is required."
}

# @() keeps a single result an array. PowerShell would otherwise return the string "python",
# and $pythonCommand[0] would be "p".
$pythonCommand = @(Get-PythonCommand)
if ($pythonCommand.Count -gt 1) {
    & $pythonCommand[0] $pythonCommand[1] -m pip install --user --upgrade $source
} else {
    & $pythonCommand[0] -m pip install --user --upgrade $source
}
if ($LASTEXITCODE -ne 0) {
    throw "gitmortem install failed: pip exited with code $LASTEXITCODE."
}

Write-Output ""
Write-Output "gitmortem installed."
Write-Output "Try:"
Write-Output "  python -m gitmortem HEAD~1"
