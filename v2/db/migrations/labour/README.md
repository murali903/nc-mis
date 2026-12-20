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

No scripts yet.
