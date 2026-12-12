# v0.49.0 feature review

Implements the follow-ups on #461 and #470: shared garages, per-garage view/edit
access, custodian labels, image summaries and both mileage chart modes.

## Design reference lock

The existing May layout, type, blue action colour, light/dark surfaces and spacing
remain the visual target. Refero references inform these specific interactions:

- [Tango members](https://refero.design/pages/fa6a0377-1d28-4bc0-9cd5-01d887cba04a):
  member rows with a separate role control and explicit save action.
- [Chargetrip analytics](https://refero.design/pages/43378817-eafe-41a7-bfd0-7e0e9f527489):
  filters and a view selector above the chart, with exports as explicit actions.

No new visual theme, imagery or frontend dependency is introduced. Summary images
are rendered from real vehicle data with Pillow.

## Access policy

Ungrouped vehicles retain their existing owner, individual sharing and instance
sharing rules. Grouped vehicles use garage membership instead. Garage owners and
app admins manage membership and assignments; global account roles cap writes.
Editors may log and edit vehicle data; deleting a vehicle retains the existing
vehicle-owner rule. Original vehicle ownership and legacy sharing are stored,
not rewritten, when a vehicle moves into a garage.

A garage selector filters collection views only. Direct-link authorisation and
backups use the complete accessible set. Revocation applies to reads, exports,
files, API writes, calendar subscriptions and notifications. Garage upload URLs
require vehicle access. Existing ungrouped upload URLs retain their previous
behaviour; branding remains public. This avoids changing old integrations during
the default upgrade.

## Data compatibility

The migration adds three tables and two nullable vehicle columns. It separately
checks columns and foreign keys because startup schema recovery can add a column
before Alembic gets to install its constraint. Existing vehicles remain ungrouped;
no old rows or shares are reassigned. SQLite rehearsal against the previous
populated release retained all existing rows and installed the garage foreign key.

Backups retain grouping, labels and standalone readings. On restore, garage access
is never granted automatically to matching local usernames. The preview and result
warn that membership should be reviewed. Existing vehicles are never moved by a
backup merge, and a read-only target is rejected before modification.

Mileage period values are estimates, not measured daily driving. Decreasing meter
spans are excluded. Standalone readings update latest/annual meter figures without
changing the existing fuel-consumption or cost-per-distance calculations.
