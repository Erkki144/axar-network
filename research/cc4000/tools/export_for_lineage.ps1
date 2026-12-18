<#
  CC4000 lineage input export. LOCAL ONLY: run on the owner's computer against the restored,
  read-only copy. Output contains object names and SQL text, so it must stay on that computer.
  Only `tsql_lineage.py --public` output (numbers / anonymous indices) may be published.

  Reads only: sys.objects, sys.sql_modules, sys.columns, sys.sql_expression_dependencies.
  Writes nothing to the database. Works with Windows PowerShell 5.1, no extra modules.

  .\export_for_lineage.ps1 -Server "localhost\SQLEXPRESS" -Database "CC_COPY01" -Out "C:\cc4-lineage\01"
#>
param(
  [Parameter(Mandatory = $true)][string]$Server,
  [Parameter(Mandatory = $true)][string]$Database,
  [Parameter(Mandatory = $true)][string]$Out
)
$ErrorActionPreference = "Stop"
$cs = "Server=$Server;Database=$Database;Integrated Security=True;ApplicationIntent=ReadOnly"
$cn = New-Object System.Data.SqlClient.SqlConnection $cs
$cn.Open()
function Q([string]$sql) {
  $cmd = $cn.CreateCommand(); $cmd.CommandText = $sql; $cmd.CommandTimeout = 300
  $t = New-Object System.Data.DataTable; $t.Load($cmd.ExecuteReader()); return ,$t
}
New-Item -ItemType Directory -Force -Path (Join-Path $Out "modules") | Out-Null
$utf8 = New-Object System.Text.UTF8Encoding $false

# 1) module definitions: procedures, functions, triggers (one file each)
$mods = Q @"
SELECT s.name AS sch, o.name AS name, o.type AS type, m.definition AS def
FROM sys.sql_modules m JOIN sys.objects o ON o.object_id = m.object_id
JOIN sys.schemas s ON s.schema_id = o.schema_id
WHERE o.type IN ('P','FN','IF','TF','TR') AND o.is_ms_shipped = 0
"@
$n = 0
foreach ($r in $mods.Rows) {
  if ($r.def -is [System.DBNull]) { continue }   # WITH ENCRYPTION: counted below, not guessed
  $safe = ($r.sch + "." + $r.name) -replace '[\\/:*?"<>|]', '_'
  [System.IO.File]::WriteAllText((Join-Path $Out "modules\$safe.sql"), $r.def, $utf8); $n++
}
$enc = ($mods.Rows | Where-Object { $_.def -is [System.DBNull] }).Count

# 2) column catalogue
$cols = Q @"
SELECT t.name AS tbl, c.name AS col FROM sys.columns c JOIN sys.tables t ON t.object_id = c.object_id
WHERE t.is_ms_shipped = 0 ORDER BY t.name, c.column_id
"@
$lines = @("table,column") + ($cols.Rows | ForEach-Object { '"' + $_.tbl + '","' + $_.col + '"' })
[System.IO.File]::WriteAllLines((Join-Path $Out "columns.csv"), $lines, $utf8)

# 3) catalogue dependencies (ground truth for --validate-deps)
$deps = Q @"
SELECT OBJECT_NAME(d.referencing_id) AS m, d.referenced_entity_name AS r
FROM sys.sql_expression_dependencies d
JOIN sys.objects o ON o.object_id = d.referencing_id
WHERE o.type IN ('P','FN','IF','TF','TR') AND d.referenced_entity_name IS NOT NULL
"@
$dl = $deps.Rows | ForEach-Object { '"' + $_.m + '","' + $_.r + '"' }
[System.IO.File]::WriteAllLines((Join-Path $Out "deps.csv"), [string[]]$dl, $utf8)
$cn.Close()
"modules written: $n; encrypted (not readable): $enc; columns: $($cols.Rows.Count); dependency rows: $($deps.Rows.Count)"
