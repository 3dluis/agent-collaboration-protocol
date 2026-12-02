# Run in an elevated PowerShell on an isolated Windows Server lab host.
param(
  [Parameter(Mandatory)][string]$AcpHome,
  [Parameter(Mandatory)][string]$Group,
  [Parameter(Mandatory)][string]$UserA,
  [Parameter(Mandatory)][string]$UserB
)
$ErrorActionPreference = 'Stop'
if (-not [IO.Path]::IsPathFullyQualified($AcpHome) -or $UserA -eq $UserB) {
  throw 'ACP_HOME must be absolute and accounts distinct'
}
foreach ($name in @($Group, $UserA, $UserB)) {
  if ($name -notmatch '^[A-Za-z][A-Za-z0-9_-]*$') { throw "Invalid account/group: $name" }
}
if (-not (Get-LocalGroup -Name $Group -ErrorAction SilentlyContinue)) {
  New-LocalGroup -Name $Group | Out-Null
}
foreach ($account in @($UserA, $UserB)) {
  if (-not (Get-LocalUser -Name $account -ErrorAction SilentlyContinue)) {
    $password = Read-Host "Password for $account" -AsSecureString
    New-LocalUser -Name $account -Password $password | Out-Null
  }
  if (-not (Get-LocalGroupMember -Group $Group | Where-Object Name -Like "*\$account")) {
    Add-LocalGroupMember -Group $Group -Member $account
  }
}
New-Item -ItemType Directory -Path $AcpHome -Force | Out-Null
icacls $AcpHome /inheritance:r /grant:r "${Group}:(OI)(CI)M" 'Administrators:(OI)(CI)F' | Out-Null
Write-Output "ACP_HOME=$AcpHome"
Write-Output 'Accounts created. Validate Windows storage primitives with acp doctor before running any protected operation.'
