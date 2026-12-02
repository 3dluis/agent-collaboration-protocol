param(
    [double]$Interval = 5,
    [switch]$Once
)
if (-not $env:ACP_HOME -or -not [System.IO.Path]::IsPathFullyQualified($env:ACP_HOME)) {
    throw 'ACP_HOME must be an absolute shared path'
}
$arguments = @('-m', 'acp', 'watch', '--scope', 'project', '--interval', "$Interval")
if ($Once) { $arguments += '--once' }
& python @arguments
exit $LASTEXITCODE
