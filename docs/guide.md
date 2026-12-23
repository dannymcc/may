# May user guide

[Back to May](../README.md)

[Installation](#installation) · [Configuration](#configuration) · [Garages and mileage history](#garages-and-mileage-history) · [Usage](#usage) · [Admin Settings](#admin-settings) · [User Roles](#user-roles) · [API](#api) · [Integrations](#integrations) · [Supported Languages](#supported-languages) · [Tech Stack](#tech-stack) · [Troubleshooting](#troubleshooting) · [Security and vulnerability reports](#security-and-vulnerability-reports) · [Contributing](#contributing)

## Installation

### Quick Start with Docker

For a new installation, run these commands on a machine with Docker Compose, curl and OpenSSL. They create a directory, download the Compose file and generate a unique key for May.

```bash
mkdir may && cd may &&
curl -fsSLO https://raw.githubusercontent.com/dannymcc/may/main/docker-compose.yml &&
key=$(openssl rand -hex 32) &&
printf 'SECRET_KEY=%s\n' "$key" > .env &&
docker compose up -d &&
docker compose logs may
```

Or run directly with Docker:

```bash
docker run -d \
  --name may \
  -p 5050:5050 \
  -v may_data:/app/data \
  -e SECRET_KEY="$(openssl rand -hex 32)" \
  -e PUID=1000 \
  -e PGID=1000 \
  ghcr.io/dannymcc/may:latest
```

> **Running as a specific user (PUID/PGID):** May follows the [linuxserver.io](https://docs.linuxserver.io/general/understanding-puid-and-pgid/) convention. Set the optional `PUID` and `PGID` environment variables to make the container run as a specific host user/group so bind-mounted data is owned correctly. They default to `1000:1000`. On Unraid, set `PUID=99` and `PGID=100`.

Access the application at `http://localhost:5050`

**First-time login:**
- Username: `admin`
- Password: Check your container logs for the auto-generated password

On first run, if no `ADMIN_PASSWORD` environment variable is set, May generates a secure random password and prints it to the console:

```
============================================================
SECURITY NOTICE: Default admin account created
Username: admin
Password: <randomly-generated-password>
Please change this password immediately after first login!
Set ADMIN_PASSWORD environment variable to avoid this message.
============================================================
```

To view the password, run:
```bash
docker logs may
```

💡 **Tip:** Set `ADMIN_PASSWORD` in the Compose service’s environment block to use a fixed password.

### Manual Installation

```bash
# Create virtual environment
python3 -m venv venv
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Compile the translation catalogues (the .mo files are build artefacts and
# are not in the repository; the app also rebuilds stale ones on startup)
pybabel compile -d app/translations

# Run the application
python run.py
```

### Optional mutual TLS

Self-hosters can require device certificates before May's login with the [mTLS deployment guide](mtls.md). It includes a standalone Caddy Compose stack, certificate setup and verification checks.

## Configuration

Copy `.env.example` to `.env` and configure:

```bash
# Secret key for session encryption (optional)
# Generate one with: openssl rand -hex 32
SECRET_KEY=

# Database location (optional, defaults to SQLite in the app's data folder)
# Note the slashes: sqlite:///path is relative, sqlite:////path is absolute.
DATABASE_URL=sqlite:////srv/may/data/may.db
# PostgreSQL is also supported:
# DATABASE_URL=postgresql://user:password@host:5432/may

# Upload folder for attachments (optional)
UPLOAD_FOLDER=/srv/may/data/uploads
```

If you don't set `SECRET_KEY`, May generates one on first start and saves it to
`.secret_key` in its data folder, so logins survive restarts. Set it yourself if
you'd rather manage the key, or if you run more than one instance behind a load
balancer and want them to share sessions.

Compose files from before 0.54.2 passed a published placeholder such as
`change-me-in-production` when you hadn't set a key. May now ignores those
placeholders, logs a warning and uses its own generated key, so everyone has to
sign in again once after upgrading.

The `.env` file must sit next to `config.py` in the application directory, and
it is read when May starts. Variables set in the real environment take
precedence over `.env`.

Under Docker Compose, `.env` is only used for `${VAR}` substitution in
`docker-compose.yml` (for example `SECRET_KEY`). `DATABASE_URL` and
`UPLOAD_FOLDER` are set in the compose `environment:` block, so changing them
in `.env` has no effect — edit `docker-compose.yml` instead.

### Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `SECRET_KEY` | Session encryption key | Generated on first start and saved to `data/.secret_key` |
| `DATABASE_URL` | Database connection string (SQLite or PostgreSQL) | SQLite at `data/may.db` inside the application directory (`/app/data/may.db` in Docker) |
| `PUBLIC_URL` | Address of your May site, such as `https://may.example.com`, used in password reset emails. Without it, May links only to addresses an administrator has signed in on; requests from any other address get an email with the path to open instead of a link | unset |
| `UPLOAD_FOLDER` | Path for file uploads | `data/uploads` inside the application directory (`/app/data/uploads` in Docker) |
| `PUID` | User ID the container runs as (linuxserver.io convention) | `1000` |
| `PGID` | Group ID the container runs as (linuxserver.io convention) | `1000` |
| `TAILWIND_ASSET_URL` | Local Tailwind Play CDN JS path | `/static/vendor/tailwindcss.js` |
| `TAILWIND_CDN_URL` | Tailwind CDN fallback URL | `https://cdn.tailwindcss.com` |
| `HTMX_CDN_URL` | HTMX CDN URL | `https://unpkg.com/htmx.org@1.9.10` |
| `ALLOW_SELFHOSTED_WEBHOOK` | Allow ntfy/webhook receivers on a trusted private LAN; see [Security](../SECURITY.md) | `0` (`Disabled`) |
| `OIDC_ISSUER` | OpenID Connect issuer URL; with client id and secret set, enables "Sign in with SSO" | unset |
| `OIDC_CLIENT_ID` / `OIDC_CLIENT_SECRET` | Client credentials registered at the provider | unset |
| `OIDC_SCOPES` | Scopes requested | `openid email profile` |
| `OIDC_PROVIDER_NAME` | Button label: "Sign in with …" | `SSO` |
| `OIDC_REDIRECT_URI` | Exact callback URL, needed behind a TLS-terminating proxy | `<host>/auth/oidc/callback` |
| `OIDC_AUTO_CREATE` | Create an account on first SSO sign-in | `true` |
| `OIDC_LINK_BY_EMAIL` | Link an existing account on its first SSO sign-in by verified email. Only safe when you trust every account holder (see below) | `false` |
| `OIDC_ADMIN_GROUP` | Group that makes a user admin (synced every sign-in); add `groups` to `OIDC_SCOPES` | unset |
| `OIDC_GROUPS_CLAIM` | Claim holding the user's groups | `groups` |
| `OIDC_DISABLE_PASSWORD_LOGIN` | Hide and refuse username/password sign-in and self-registration; SSO sign-in still creates accounts while `OIDC_AUTO_CREATE` is on. Have existing users link SSO in Settings first: once it's on, unlinked accounts can't sign in unless `OIDC_LINK_BY_EMAIL` is on | `false` |

The other `OIDC_*` settings only take effect when `OIDC_ISSUER`, `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET` are all set; without them SSO is off and `OIDC_DISABLE_PASSWORD_LOGIN` does nothing.

SSO accounts are matched on the provider's `sub`. To link an existing account, sign in with your password and use **Settings → Account & Security → Link**. An SSO sign-in whose email matches an unlinked account is refused, because with self-registration open someone could register that address first and keep its password. `OIDC_LINK_BY_EMAIL=true` links on first sign-in instead, and only when the provider marks the email as verified. May does not verify the email on an account: anyone who can register, or any existing user (who can change their own email in Settings), can put someone else's address on an account they control and keep its password after the link. Turn it on only for an instance where you trust every account holder, such as a household, and keep self-registration off.

By default, Tailwind loads from `app/static/vendor/tailwindcss.js` and falls back to the CDN URL if the local asset is missing.

## Garages and mileage history

Use **Manage garages** above the dashboard to create a household or work garage.
Add existing May users as **Read-only** or **Editor**, then assign vehicles.
Garage owners and app admins manage members and vehicle assignments. Account
roles still apply: a read-only account cannot gain editing rights through a
garage. Select a garage to filter dashboard totals, charts and vehicle-data
lists; backups continue to include all vehicles you can access.

Existing vehicles stay **Ungrouped** after upgrading. Their ownership and sharing
are unchanged. Once assigned, garage membership controls access instead of the
stored vehicle sharing settings. Moving a vehicle back to Ungrouped restores
those settings. A garage must be empty before deletion, and ownership must be
transferred before its owner's account can be deleted. An optional **Custodian**
name on a vehicle can identify a family member who does not use May.

On a vehicle page, open **Mileage history** to record a dated meter reading
without making up a fill-up or trip. The cumulative chart combines recorded
sources, using each day's highest reading. Weekly and monthly views are
**estimates**, distributing each observed increase evenly between reading dates;
decreasing spans are excluded. Values use the vehicle's distance or engine-hour
unit. Manual readings update the latest reading and annual mileage tracking;
they do not change fill-to-fill consumption or running-cost distance rules.

**Export summary as PNG/JPEG** downloads a shareable image from the vehicle page.
Image summaries require vehicle access. Uploaded files for garage vehicles also
follow garage membership. Existing upload URLs for ungrouped vehicles retain
their previous behaviour. You can send a downloaded summary image to relatives
without giving them an account. Existing PDF reports remain available.

JSON and full ZIP backups include garages, custodians and manual readings.
When restoring into another account or instance, garage membership metadata is
retained in the export but is **not automatically granted** to local accounts:
review and add members after restoration. Existing garage memberships are not
rewritten when merging into an already present vehicle.

## Usage

### Dashboard
The main dashboard shows an overview of all your vehicles with key statistics:
- Total fuel costs and consumption averages
- Recent fuel logs and expenses
- Upcoming reminders and overdue alerts
- Vehicle photo cards showing make/model/year and fuel type at a glance

### Vehicles
Add and manage your vehicles with detailed information:
- Make, model, year, and registration
- Fuel type and tank capacity, and the usable battery capacity of an electric or plug-in hybrid vehicle
- Custom specifications and notes, with web addresses in notes shown as clickable links (useful for pointing at a document kept in Paperless or similar)
- **Trailers and caravans**: choose **Trailer** or **Caravan** as the vehicle type and its fuel type becomes **No fuel**. Fuel logs and charging are hidden for it and refused by the forms, the REST API, imports and Home Assistant; tyres, expenses, documents, maintenance schedules and reminders work as for any vehicle. **No fuel** can also be chosen for any other vehicle
- **Vehicle cards**: each card on the vehicle list shows the latest odometer reading (or engine hours) from any record, with quick buttons to log fuel, a charging session, an expense, a trip or a reminder. Only the actions you may use for that vehicle appear. Garages are switched with tabs at the top of the list, and **Add Garage** sits beside **Add Vehicle** for users who may create garages
- **Tracking Unit**: Choose whether a vehicle's odometer counts distance or engine hours — plant and machinery are metered in hours, and their consumption and running costs are worked out per hour rather than per mile. The unit is fixed once anything has been logged against the odometer, since changing it would reinterpret every existing reading. Readings and the figures beside them are labelled in hours throughout ("h", "L / h", "Cost per h"), every form that records a reading calls the field "Engine hours" rather than "Odometer" — including the trip and charging forms — and a maintenance schedule for such a vehicle is set in engine hours instead of kilometres or miles. The CSV exports state each row's own unit, so engine hours are never filed under a distance heading alongside the cars, and the Home Assistant endpoints report the unit the reading is actually in — `unit_distance` (and `distance_unit` on the stats endpoint) is `h` for such a vehicle rather than the account's distance preference. Where a total spans both kinds of vehicle, as the dashboard and the trip summaries can, it says "mixed units" rather than adding engine hours to miles and calling the result a distance. The tracking unit is set on the vehicle page and is still neither exposed nor settable over the REST API; vehicles created there are tracked by distance
- **Photo Gallery**: Upload as many photos per vehicle as you like from the "Photos" section on the vehicle page. Any of them can be set as the main photo — the one shown on the dashboard and vehicle list — and the vehicle page steps through the rest with left/right arrows
- **Photo Editor**: Choose a photo or select **Edit photo** on the vehicle page. Drag to position, pinch or use the zoom slider, rotate, reset and save the square crop. **Set as main** opens the same editor for a gallery photo. On the vehicle form, **Use photo** prepares the crop and saving the vehicle applies it. Previously saved source photos stay in the gallery.
- **Vehicle Sharing**: Mark a vehicle as "Shared" to make it visible and loggable by all users on the instance
- **Upcoming Maintenance**: Vehicle detail pages show a live panel of scheduled maintenance tasks, with overdue and due-soon alerts
- **Parts & Consumables**: Collapsible section on the vehicle page remembers your expand/collapse preference per vehicle
- **PDF Report**: The "PDF" button downloads a summary of the vehicle, its specifications, its parts and consumables, its fuel logs and its expenses. "PDF + Receipts" does the same and appends the receipt images attached to those entries, which is the version to hand to an accountant or employer. Non-image attachments (PDF scans, for example) are listed at the end of the report rather than embedded.
- **Service Timeline**: Combined history of fuel, expenses, and charging, including any notes recorded against an entry and links to its attachments
- **Expenses by Category**: A collapsible bar chart on the vehicle page breaking that vehicle's expenses down by category, alongside the dashboard chart covering the whole fleet. Vehicles with no expenses recorded do not show it.
- **Statistics**: The "Statistics" button on the vehicle page opens a detailed breakdown for all time, the last 12 months, this year, any single year or a custom date range. It shows consumption, fuel price, days and distance between fill-ups, and volume and cost per fill-up as average, lowest, highest and latest values; fill-up counts and fuel cost per day and per distance; monthly costs by category with a cumulative total; cost per category per day and per distance; the largest expenses; distance per month with monthly and yearly estimates; a year-by-year table; and the fuel stations used. Consumption uses the same full-tank spans as the vehicle page, so a missed fill-up removes only its own span. Distances follow the vehicle's readings from fill-ups, charging sessions, trips and odometer readings, interpolated at the period's edges. Bi-fuel vehicles get a section per fuel.

#### Starting odometer

The optional **Starting odometer** field on a vehicle records the reading when
cost tracking began, in the vehicle's odometer unit (or engine hours).

- Leave it blank and Total Distance is the span between the lowest and highest
  reading logged at a fill-up or charging session, or the full Tessie odometer
  for a Tessie-connected vehicle.
- Enter a value, including zero, to measure from that reading instead.
  Tessie-connected vehicles use the Tessie reading as the endpoint.
- Readings on expenses do not extend this distance. Trip readings are used only
  when fill-ups and charging sessions provide fewer than two readings between
  them. With no usable endpoint, or a starting reading at or above the endpoint,
  distance is zero and no cost-per-distance rate is calculated.

This affects Total Distance and cost-per-distance statistics, not fuel economy.
Costs are not date-filtered by the field, so choose a starting reading matching
the costs you track. JSON backups preserve this value.

### Fuel Logs
Track every fill-up with:
- Date, odometer reading, and fuel amount
- Total cost and price per unit
- An optional discount per unit and an optional **flat discount** off the whole fill-up, such as a loyalty-card reward. Both come off before the total: total = volume × (price − discount per unit) − flat discount, and a unit price worked out from the total adds them back
- **Paid in another currency**: when you fill up abroad, open this section on the full form, enter the currency code, the exchange rate (how much of your own currency one unit of it is worth) and the amounts as paid. May converts them into your own currency, which is what every statistic uses, and keeps the original total, currency and rate, shown under the fill-up's cost as "paid 52.30 EUR at 0.85". The same three fields are in the API, the exports and backups
- Full tank indicator for accurate consumption calculations
- Automatic MPG/L per 100km calculations
- Fuel type selection for vehicles that take more than one fuel, including hybrids (petrol or diesel), so station price charts stay grouped by the fuel actually bought
- Each fuel is measured on its own: consumption figures, averages and the consumption trend chart count only the logs of that fuel type, so an AdBlue refill on a diesel never lands in the diesel L/100km. Logs recorded before the fuel type selector existed count as the vehicle's own fuel type.
- "AdBlue/DEF" is available as a vehicle's secondary fuel type, for the fluid a diesel tracks alongside its fuel. It is an exhaust additive rather than a fuel, so it is not offered as a vehicle's own fuel type and counts as no tailpipe CO2.
- The fuel log list shows the fuel type of each entry
- Optional sales tax paid on the fill-up (VAT, GST/HST/PST, or whatever applies where you are), entered as the amount shown on the receipt and treated as part of the total cost rather than added to it. Where more than one tax applies, enter the sum. The fuel log list totals it by calendar year, each fill-up's tax is shown under its cost, and the figures appear in the vehicle PDF report, the CSV and JSON exports and the API. Quick entry mode does not ask for it, so a fill-up logged that way records no tax and the yearly total will be short by that amount; edit the log afterwards to add it.

Saving a fuel log returns you to the fuel log list, unless you started from a vehicle page, in which case you go back to that vehicle. Deleting one does the same: from the fuel log list you stay on the list, from a vehicle page you return to that vehicle. Notes behave the same way.

#### Dual-fuel vehicles (petrol + LPG)
Give the vehicle a secondary fuel type and each fill-up gets a **Fuel Type**
selector. May then keeps the two fuels apart: each fuel gets its own average on
the vehicle page, built only from fill-ups of that fuel, because a combined
figure would describe neither.

The odometer cannot say which kilometres were run on LPG and which on petrol,
so a fill-up of a dual-fuel vehicle also asks for **Distance on this fuel** —
how far the car ran on that fuel since your last fill-up of it. This is only
needed where it is genuinely ambiguous: a stretch in which you filled with one
fuel only is worked out from the odometer as usual, so a car converted to LPG
keeps its earlier petrol figures. Where the two fuels are mixed and that
distance is missing, the page says the figure cannot be worked out without it
rather than showing one derived from the wrong distance.

The distance is entered in the vehicle's own unit, the one its odometer reads
in. Both the fuel type and the distance attributed to it appear in the CSV and
JSON exports, in backups and over the REST API, where they can be set on a
fill-up as well as read. The `average_consumption` figure in the API's vehicle
stats covers the vehicle's primary fuel; the per-fuel figures are on the vehicle
page. A diesel tracking AdBlue is not a dual-fuel vehicle for this purpose —
AdBlue propels nothing — so it is never asked for the distance.

### EV Charging
Log charging sessions for electric and plug-in hybrid vehicles:
- Date, optional start and end times, and the odometer reading
- Energy added in kWh, state of charge at each end, and cost — the total is worked out from the price per kWh where you do not enter it yourself
- Charger type, location and network, so home and public charging can be told apart. Networks and locations you have used before are suggested as you type, and picking a previous location fills in its network, charger type and price per kWh where those are still empty
- Enter the total cost instead of the price per kWh and the price is worked out from the kWh, then saved and shown in the history
- **Duplicate** on any session opens a new one pre-filled from it, ready for the new readings
- With a usable battery capacity set on the vehicle, each session shows an estimate of the consumption since the previous charge: the drop in state of charge times the capacity, over the distance driven. It is labelled as an estimate, since the displayed charge level is not exact and charging losses are not counted
- The list is ordered by date, most recent first; sessions sharing a date are ordered by their odometer reading, so the most recent charge sits at the top. This matters most on a plug-in hybrid, which may be charged several times in a day

Consumption uses completed intervals between charges at your usual reference level, which does not need to be a full battery. Mark lower charges as **Partial charge**: their energy accumulates until the next reference charge. A run of partial charges does not extend the completed average. Mark **Missed charge** on the first recorded session after an unrecorded charge; the affected interval is excluded, and subsequent complete intervals can count again. State-of-charge percentages are optional. For same-day sessions, recorded start times determine the calculation order. Date-only records retain odometer ordering; mixed timed/untimed sessions or duplicate times make intervals touching that day ambiguous and exclude them from consumption.

The first charge establishes the starting reading; its energy belongs before the measured interval. Consumption figures may therefore change after upgrading to v0.50.0, correcting earlier averages that included this opening energy. All recorded kWh, costs, readings and files remain intact. Historical sessions start with both annotations unchecked; edit partial or missed sessions where needed. Existing API clients and old backups can omit the new flags.

### Expenses
Categorize all vehicle-related costs:
- Maintenance & Repairs
- Service
- MOT
- Inspection (roadworthy checks)
- Insurance
- Tax & Registration
- Parking & Tolls
- Accessories
- Other expenses

Record odometer readings alongside costs, and expand any expense row to see vendor, notes, and links to any attached receipts inline. An expense can have several receipts — select more than one file when adding or editing it. An odometer recorded against an expense counts towards the vehicle's latest reading, alongside fuel logs, trips and charging sessions. Saving an expense returns you to the expenses list, unless you started from a vehicle page, in which case you go back to that vehicle.

Use the Vehicle and Category dropdowns and Description search in the Expenses table headers, then select **Apply** (or press Enter in the search field). Filters combine within the selected garage, stay in the URL when you reload or share the page, and update the vendor totals. **Clear filters** restores the full list for that garage. Select a column heading to sort by date, vehicle, category, description, odometer or cost, and again to reverse it. Editing or deleting an expense returns you to the list with the same filters and order.

An optional **Recurring maintenance** section on the expense form marks an existing maintenance schedule as done, or starts a new one with an interval in distance (or engine hours), months or both, so a service is logged once rather than twice. The expense's date and reading count as the last time the work was done. A schedule already done after the expense's date is left as it is.

### Trips
Log journeys for mileage and tax records:
- Date, purpose, start and end locations, and the odometer at each end
- Optional fuel gauge readings at the start and end of the trip, entered as a percentage of a full tank
- Where the vehicle has a tank capacity set, the fuel used on the trip is worked out from those readings and shown on the trip list, giving a per-trip view of consumption between fill-ups
- Reusable templates for journeys you make often, and a business/personal summary report per year
- The list is ordered by date, most recent first; trips sharing a date are ordered by their odometer reading, so the journey you drove last sits at the top

### Reminders
Never miss important dates:
- MOT/Inspection due dates. For UK vehicles, refreshing the DVLA details adds an "MOT due" reminder on the MOT expiry date, 30 days' notice, and moves it when the expiry changes. A completed reminder, or an MOT reminder of your own on another date, is left alone
- Service intervals
- Insurance renewals
- Tax payments
- Custom reminders with flexible recurrence
- **Log expense**: record what an outstanding reminder cost. The expense form opens pre-filled with the vehicle, the reminder's title and a matching category; saving it records the expense, ticks the reminder off and schedules its next occurrence. The cost is typed at that point, so reminders for fees that change — registration, for instance — stay accurate.

### Maintenance Schedules
Plan regular maintenance tasks:
- Set intervals by mileage or time (e.g., oil change every 10,000 km or 12 months)
- A vehicle tracked in engine hours takes its interval in hours instead (e.g., every 250 hours). The km and miles boxes are hidden for it, since no distance interval could be compared against an hour reading, and "due soon" means within 25 hours rather than 500
- Track completion history
- Automatic reminder generation
- Link to expenses when completed, or create a schedule straight from an expense

### Tire Sets
Track summer, winter and all-season sets separately:
- Record a set with its type, size, purchase date, purchase odometer and cost
- Put a set on or take it off with a date and odometer reading; fitting a set
  automatically takes the set currently on the vehicle off at the same reading
- The distance covered on each set is the sum of every period it spent fitted,
  measured against the vehicle's latest odometer reading while it is still on
- Retire a set when it is worn out or sold; the history stays
- Enable **Track tread depth** when adding or editing a tire set. Enter only the
  wheels you measured in the vehicle diagram. The date and optional odometer
  or engine-hour reading apply to the batch. Use **Individual measurements**
  for a named tire or a spare. Edit or delete an existing reading from its history
- Choose **Tire assignment** when rotating a tire. Each physical tire keeps its
  history across position changes. **Replace tire** starts a separate history
  at that wheel and preserves the previous tire's readings
- The collapsed history shows depth, date, position and the recorded odometer
  or engine hours. It shows distance on the set when a reading matches a known
  fitting period. Turning tracking off hides the history and keeps the readings
- Choose **mm** or **1/32″ (US)** under **Settings → Units & Values → Tread depth**.
  In US mode, `6` and `6/32` both mean six thirty-seconds of an inch. Exports and
  stored values always use millimetres
- Warning and replacement thresholds are optional per set. Blank fields disable
  the corresponding warning. Set the warning threshold at or above the
  replacement threshold
- JSON and full ZIP backups keep tire identities, thresholds and measurements.
  Restore skips duplicate measurements

### Recurring Expenses
Track regular payments:
- Insurance premiums
- Road tax
- Subscriptions and memberships
- Custom recurrence patterns (monthly, quarterly, yearly)
- An optional vendor / service provider, carried on to every expense the
  schedule creates
- Automatic calendar integration

### Documents
Store important vehicle documents:
- Insurance certificates
- Registration documents
- Service manuals and instruction booklets (up to 300MB)
- MOT certificates
- Any file type (PDF, images, Word, Excel, text, ePub) with expiry date tracking
- Search by title, description, file name, reference number, type or vehicle
- View PDFs, images, text and CSV files in the browser without downloading them

### Fuel Stations
Save your favorite stations:
- Quick selection during fuel logging
- Track prices at different stations
- Notes and location information
- UK stations can pull live prices from the government fuel price feeds
  (see [UK Fuel Prices](#uk-fuel-prices))

### Notifications
Configure your preferred notification method:
- **Email**: sent through an SMTP server or [Resend](https://resend.com), whichever the admin chooses
- **ntfy**: Free push notifications via ntfy.sh or self-hosted
- **Pushover**: iOS/Android push notifications
- **Webhook**: HTTP POST for Home Assistant, Discord, Slack, etc.

### Import and restore
**Settings → Import / Export → Import Data** holds the import options, including
**Restore May Backup** for moving data from another May instance:

- It takes either file the export page produces — the JSON export (`.json`) or
  the full backup (`.zip`). A full backup also brings across documents,
  attachments and vehicle images; a JSON export carries the records only.
- The restore merges into the account you are signed in as. Nothing is deleted
  or overwritten, and records already present are skipped rather than
  duplicated, so running the same backup twice is harmless.
- A preview of exactly what will be added is shown before anything is written,
  and nothing is saved until you confirm it.

Imports from Hammond, Clarkson and Fuelly live in the same place.

### Historical readings, maintenance and tire axles

From v0.44.0, leave the fuel odometer field blank when the reading was not
recorded. Older zero readings are retained but excluded from consumption until
confirmed: edit the entry and enter `0` if it really was zero. Positive readings
remain usable. An unknown reading inside a fill-to-fill interval makes that
interval unsuitable for consumption calculations; other complete intervals
still contribute. CSV exports leave unknown readings blank, and backups retain
whether a reading was confirmed.

Open **Maintenance History** from the maintenance list or a vehicle to see
recorded services and existing maintenance expenses. Completing a schedule
records a service even without an expense. Editing or deleting the schedule
keeps its history. Upgrades retain the last known service details, but cannot
recover values overwritten before this version.

When fitting tires, select **Front axle**, **Rear axle**, or **All axles**.
Front and rear pairs can stay fitted simultaneously. Replacing one axle of an
all-axle set keeps the unaffected pair fitted and continues its distance history.

UK fuel lookups still use the configured retailer feeds. Failed feeds now have
clearer diagnostics; they do not erase saved prices. Government Fuel Finder API
support is still pending verification of its authenticated API contract.

## Admin Settings

Administrators can configure:
- **Email provider**: an SMTP server, or Resend with an API key and a sender address on a domain verified
  in Resend. Reminder emails, password resets and test emails all use the chosen provider; the
  Resend API key is never shown again once saved
- **Pushover**: Application token for push notifications
- **DVLA API**: API key for UK vehicle lookups ([get one here](https://developer-portal.driver-vehicle-licensing.api.gov.uk/))
- **UK Fuel Prices**: live forecourt prices for saved stations (see below)
- **Branding**: Custom logo, app name, tagline, and primary color
- **User Management**: Create, edit, and manage user accounts, including each account's role

## User Roles

Every account has a role, set by an administrator when the account is created
or from Settings → Users → Edit:

| Role | What the account can do |
| --- | --- |
| **Editor** | Full control of the vehicles and data the account can see. This is the default, and matches how May behaved before roles existed. |
| **Contributor** | Record fuel fill-ups and charging sessions. Everything else — expenses, maintenance, trips, reminders, vehicles — is read-only. Suited to drivers. |
| **Viewer** | See everything the account has access to, but change nothing. Suited to a vehicle owner who only wants the figures. |

Administrators always have full access to every vehicle, including private
Ungrouped vehicles, whatever role is stored against them. Removing an admin
from a vehicle's sharing list does not revoke that access. Garage selections
still filter the admin's lists.

For other accounts, roles decide what they may *change*; ownership, sharing
and garage membership decide what they can *see*.

Roles apply everywhere, not just in the browser: the REST API and the Home
Assistant endpoints refuse writes the account's role does not cover, returning
`403` with a `permission_denied` code. Every account can still manage its own
settings, password, notifications and API key.

## API

May includes a REST API for automation and integrations:

```bash
# Generate an API key in Settings > API
curl -H "Authorization: Bearer may_your_api_key" \
  http://localhost:5050/api/v1/vehicles
```

Vehicles, fuel logs, expenses, trips, charging sessions, notes, and reminders can
all be read and created through the API. Completing a recurring reminder
(`POST /api/v1/reminders/{id}/complete`) creates the next one, as it does in the
browser. Tire sets can be managed too: create and edit sets,
fit them to an axle and take them off (`POST /api/v1/tire-sets/{id}/fit` and
`/remove`), correct fitting records, and record tread depth readings, under the
same rules as the web pages. See the API documentation at `/api/docs` when
logged in.

## Integrations

### UK Fuel Prices

#### Government Fuel Finder

Register for API access through the [government Fuel Finder service](https://www.gov.uk/guidance/access-the-latest-fuel-prices-and-forecourt-data-via-api-or-email).
Set `FUEL_FINDER_CLIENT_ID` and `FUEL_FINDER_CLIENT_SECRET` in the container environment,
then enable **Settings → Integrations → UK Fuel Prices**. The example Compose file
passes these variables from your environment or `.env` file. Keep the secret out of
version control. The settings page shows configuration status without displaying credentials.

When either variable is set, May uses Fuel Finder and requires both values; it does
not silently fall back to retailer feeds if credentials or the service fail. Leave
both unset to use the existing retailer feeds described below. An initial refresh
can take a few minutes while the paginated station and price endpoints are read
sequentially. Successful results are cached for 15 minutes; errors and incomplete
downloads are not applied. Each fuel price retains its own update date. Provider
identities are separate from retailer site IDs, with existing stations matched by
postcode when switching provider.

#### Legacy retailer feeds

UK retailers publish their forecourt prices as open JSON feeds under the
government [fuel price transparency scheme](https://www.gov.uk/guidance/access-the-latest-fuel-prices-and-forecourt-data-via-api-or-email).
May can read those feeds and record the prices against your saved stations, so
price history and Cheapest Fuel stay current without manual entry. No API key is
needed.

To use it:

1. An admin enables it in **Settings → Integrations → UK Fuel Prices**.
2. Give each saved station its postcode — that is what stations are matched on
   the first time. Where a postcode covers more than one forecourt, coordinates
   (if set) and then brand break the tie.
3. Once a station has been matched, May remembers which forecourt it stands for
   and goes straight to it on later refreshes, so a station keeps reporting the
   same forecourt even if its postcode is edited. A remembered forecourt that
   drops out of the feed is reported as unmatched rather than quietly resolving
   to a different one.
4. Prices refresh in the background every six hours, and on demand with the
   **Update UK Prices** button on the Fuel Stations page or on a single
   station's price history.

Prices are stored one row per station, fuel type and day, so re-running the
refresh updates the day's entry rather than adding duplicates. Premium grades
are recorded separately (E5 as "Petrol Premium", SDV as "Diesel Premium").

The built-in retailer list follows the gov.uk guidance page. Retailers join and
leave the scheme, so the settings panel takes an optional override — one feed
per line, either `Retailer name|https://...` or a bare URL. A feed that is
unreachable is reported and the rest still apply.

### Overnight charging

Charging sessions accept an optional `end_date` in the form, API, CSV import and
backups. If it is blank and the end time precedes the start time, May interprets
the session as ending the next day. Enter an explicit end date for sessions that
span multiple days. Charging lists show the end date/time and duration, and API
responses include `duration_minutes` when both times are known. Cost and energy
remain attributed to the session's start date. Tessie imports retain their actual
end date, including when a previously imported session is synced again.

### Home Assistant

Create vehicle sensors in Home Assistant:

```yaml
sensor:
  - platform: rest
    name: "May Vehicle Stats"
    resource: http://your-may-instance/api/ha/summary
    headers:
      Authorization: Bearer may_your_api_key
    value_template: "{{ value_json.alerts_count }}"
    json_attributes:
      - total_vehicles
      - total_cost
```

Available endpoints: `/api/ha/status`, `/api/ha/vehicles`, `/api/ha/alerts`, `/api/ha/summary`

### Calendar Subscription
Subscribe to reminders in your calendar app:

1. Go to Settings > Integrations > Calendar
2. Copy the webcal URL (for Apple Calendar, Outlook) or HTTPS URL (for Google Calendar)
3. Add as a subscribed calendar in your app

The calendar includes:
- Maintenance schedules
- Recurring expense due dates
- Document expiry dates
- Custom reminders

## Supported Languages

May is available in the following languages:

| Language | Code | Language | Code |
|----------|------|----------|------|
| English | `en` | Swedish (Svenska) | `sv` |
| German (Deutsch) | `de` | Danish (Dansk) | `da` |
| Spanish (Español) | `es` | Norwegian (Norsk) | `no` |
| French (Français) | `fr` | Finnish (Suomi) | `fi` |
| Italian (Italiano) | `it` | Japanese (日本語) | `ja` |
| Dutch (Nederlands) | `nl` | Chinese (中文) | `zh` |
| Portuguese (Português) | `pt` | Korean (한국어) | `ko` |
| Polish (Polski) | `pl` | Czech (Čeština) | `cs` |
| Russian (Русский) | `ru` | Turkish (Türkçe) | `tr` |
| Arabic (العربية) | `ar` | Hungarian (Magyar) | `hu` |

You can change your language in **Settings > Units & Values > Language**.

### Improving Translations

Translations were generated with AI assistance and may contain inaccuracies. If you spot an incorrect translation, contributions are very welcome:

1. Translation files are located in `app/translations/<lang>/LC_MESSAGES/messages.po`
2. Edit the `msgstr` value for any incorrect entry
3. Recompile with `pybabel compile -d app/translations` — the app reads the
   compiled `messages.mo`, so a `.po` edit on its own changes nothing until it
   is rebuilt
4. Submit a pull request with the `.po` only. The compiled `messages.mo` is a
   build artefact: it is not tracked, the container image builds it, and a
   local run rebuilds it whenever it is older than its `.po`. Git cannot merge
   a binary, so tracking it meant two people editing the same language
   collided with a conflict neither could resolve

### Adding a Language

A new catalogue is not offered until the language is registered:

1. Create `app/translations/<lang>/LC_MESSAGES/messages.po` from
   `app/translations/messages.pot` and translate it
2. Compile it with `pybabel compile -d app/translations` to check it builds —
   the resulting `messages.mo` is a build artefact and stays out of the commit
3. Add the code and its native name to `LANGUAGES` in `app/__init__.py` — this
   is what the settings picker and the browser language negotiation read, so a
   catalogue that is not listed there can never be selected
4. Add the language to the table above

## Tech Stack

- **Backend**: Python / Flask
- **Database**: SQLite (easily swappable)
- **Frontend**: Tailwind CSS, HTMX, Chart.js
- **Server**: Gunicorn
- **Notifications**: SMTP or Resend email, ntfy, Pushover, Webhooks
- **PDF Generation**: WeasyPrint

## Troubleshooting

### Application Won't Start
- Check that all dependencies are installed: `pip install -r requirements.txt`
- Ensure the data directory is writable
- Check logs for specific error messages

### Database Issues
- Default SQLite database is created at `data/may.db`
- Ensure the directory exists and is writable
- For schema updates, the app handles migrations automatically

### Interface Not Translated
- The compiled catalogues (`app/translations/<lang>/LC_MESSAGES/messages.mo`)
  are build artefacts, not repository files. The app rebuilds any that are
  missing or older than their `.po` on startup
- If `app/translations` is read-only, the rebuild is skipped and a warning is
  logged; build them where the files are writable with
  `pybabel compile -d app/translations`

### Notification Issues
- **Email**: Verify the email provider settings in admin settings and use **Send test email**. With
  Resend, the sender address must be on a domain verified in your Resend account; the test shows
  Resend's own error message if it isn't
- **ntfy**: Check your topic name is correct
- **Pushover**: Ensure admin has configured the app token
- **Webhook**: Verify the URL is accessible and accepts POST requests

### PDF Generation
- WeasyPrint requires system dependencies on some platforms
- On Ubuntu/Debian: `apt-get install libpango-1.0-0 libpangocairo-1.0-0`
- On macOS: `brew install pango`

## Security and vulnerability reports

Report suspected vulnerabilities through a [GitHub issue](https://github.com/dannymcc/may/issues/new),
using a title beginning with **Security:**. Issues are public: include the May
version, affected feature and a high-level impact description, and omit secrets,
private contact details, production data and live exploit payloads.
See [SECURITY.md](../SECURITY.md) for reporting guidance and the support policy.

ntfy and webhook URLs must point directly to their receiver; redirects are not
followed. Public receivers work with the default configuration. For a trusted
private LAN receiver, explicitly set `ALLOW_SELFHOSTED_WEBHOOK=1`; loopback and
link-local addresses remain blocked. These notifications connect directly,
without environment HTTP(S) proxies. ntfy tokens require HTTPS. Existing settings
are preserved when updating; see [SECURITY.md](../SECURITY.md) for the network policy.

## Contributing

Contributions are welcome! Please feel free to submit a Pull Request.

### Development Setup
1. Clone this repository
2. Create a virtual environment: `python3 -m venv venv`
3. Activate it: `source venv/bin/activate`
4. Install dependencies: `pip install -r requirements.txt`
5. Build the translation catalogues: `pybabel compile -d app/translations`
6. Run in development mode: `python run.py`

