# DemoShop example

A small SQL Server database with the problems PolyVigil is built to find, plus a workload that
keeps them visible. The quick start (`docker-compose.quickstart.yaml`) sets it all up; to use it against
your own **test** server:

```bash
sqlcmd -S <test-server> -U sa -P '<sa password>' -C -v MONITOR_PASSWORD='<new password>' -i setup.sql
# then, every 20 seconds or so:
sqlcmd -S <test-server> -U sa -P '<sa password>' -C -i workload.sql
```

`setup.sql` also creates the read-only monitoring login `polyvigil_monitor`. Never run it against production.

| Built in | Finding you should see |
|---|---|
| `Customers` has no clustered index | Heap table |
| `Orders.CustomerId` foreign key with no index, queried constantly | Foreign key without index, missing index (with `CREATE INDEX` fix) |
| Random-GUID clustered key on `Orders` + steady inserts | Index fragmentation (with `REBUILD`/`REORGANIZE` fix) |
| Two identical indexes on `OrderLines.Sku` | Duplicate index group |
| `CHECK` constraint added `WITH NOCHECK` | Untrusted constraint (with re-validation script) |
| `FULL` recovery and no backups | Stale full / log backup |
| `SELECT * ... WITH (NOLOCK)` | `SELECT *`, `NOLOCK` hint (with rewritten query) |
| `LIKE N'%...'` | Leading-wildcard `LIKE` |
| `dbo.fn_OrderYear(OrderDate) = ...`, `CONVERT(DATE, OrderDate) = ...` | Scalar UDF / non-sargable predicate |
| `VARCHAR` column compared with an `N'...'` literal | Implicit conversion (from the plan) |
| Cursor in `usp_CustomerReport` | Cursor |
| Eight un-parameterised variants of one query per round | Ad-hoc query storm |
| `usp_LegacyExport`, never called | Unused procedure (after 7 days of uptime) |

Which findings appear depends on the server's size and plan choices (a tiny container may not spill to
tempdb, for example); give it two or three analysis cycles.
