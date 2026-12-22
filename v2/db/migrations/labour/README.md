# Labour module: database migrations

Numbered SQL scripts for the Labour Bills and DLR module. The application never
runs these: they are run by hand, in order. Full rules and the list of scripts are
in `v2/docs/labour/design.md`, section 7.

Each change is two files:

- `NNNN_name.sql`: the change. Additive only, safe to run twice.
- `NNNN_name.rollback.sql`: removes exactly what the change added.

## Running one

1. Back up the live schema.
2. Run the script on the test schema (`mis_dev`).
3. Open the existing screens on the test address and check they still work.
4. Run the script on the live schema (`mis`).
5. Check the existing screens on the live address.
6. If anything is wrong at step 3 or 5, run the rollback file on that schema.

## Before running any script

In the same run, first choose the schema:

```sql
SET search_path TO mis_dev;   -- test
-- or
SET search_path TO mis;       -- live
```

Every script stops with "Wrong schema" if the chosen schema has no `sites` and
`members` tables, so the labour tables cannot land in the wrong place.

## Scripts

| # | File | Adds |
|---|---|---|
| 0001 | `0001_labour_foundation.sql` | migration record table; four nullable columns on `sites`; labour team, head-office roles and work order limits tables |
| 0002 | `0002_labour_masters.sql` | work head names, work heads, sub-heads, labour categories (nine starting rows), labour vendors |
| 0003 | `0003_labour_work_orders.sql` | work orders, their revisions and items, and the site engineers assigned to them |
| 0004 | `0004_labour_attendance.sql` | daily labour entry: days, entries, lines, revisions, engineer absences |

The application switches the labour module off until every script it needs has been run, so run a
new script on a database before (or straight after) deploying the code that needs it.
