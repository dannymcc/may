# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

This file starts at 0.28.0. Notes for earlier releases are on the
[GitHub releases page](https://github.com/dannymcc/may/releases).

## [Unreleased]

## [0.54.6] - 2026-12-27

This release makes signing out and changing a password end browser sessions on the server, lets rescheduled reminders notify you again, and makes large numbers easier to read with the Space separator. Everyone will need to sign in again once after upgrading.

### Fixes
- Changing a reminder's due date on the web edit page now allows a new notification for the new date, even if one was already sent for the old date. Edits that leave the due date unchanged do not trigger another notification.
- The Space thousand separator now uses a normal-width space, so large numbers look less cramped. Numbers still stay on one line, and the other separator options are unchanged.

### Security
- Signing out now ends that browser's session on the server as well as clearing its cookies. Other devices stay signed in. This applies to both password and single sign-on logins.
- Changing or resetting a password now signs the account out of its existing browser sessions. If you change your own password while signed in, the browser you are using stays signed in. API keys are not affected.
- Existing browser sign-ins, including remembered ones, are not carried over by this update, so everyone will need to sign in again once after upgrading. Browser sessions now also expire on the server one year after sign-in.

## [0.54.5] - 2026-12-27

This release fixes the calendar feed. The feed no longer fails when a vehicle has an active maintenance schedule with a due date, and event details now appear on separate lines in calendar apps. No configuration changes are needed.

### Fixes
- The calendar feed no longer fails with an error when one of your vehicles has an active maintenance schedule with a next due date. The description you enter for a schedule is now included as notes in its calendar event.
- Details in maintenance, recurring expense and document expiry events, such as the amount, due reading or reference number, now appear on separate lines instead of running together with a visible backslash and letter n between them.
- Descriptions with several lines, such as those on custom reminders, no longer put stray carriage return characters in the calendar feed. Their line breaks are now written in the standard calendar format.

### Fixed
- WebP attachments open in the browser again when May runs in Docker, instead of
  downloading.

## [0.54.4] - 2026-12-25

This release fixes a security issue in the Tessie vehicle picker. We recommend
updating if you use May's Tessie integration. If you do not, it does not affect
you. We are not aware of anyone using this issue. There are no database
migrations, and no configuration change is required.

### Security
- **Tessie vehicle picker.** When adding or editing a vehicle, choosing a car from
  your Tessie account showed its name without escaping it. Someone able to rename
  a car on that account could have made its name run as a script for whoever
  opened the list. Names are now shown as plain text.

### Fixed
- Cars with an apostrophe in their Tessie name can now be picked from the list.

### Changed
- Security issues can now be reported privately. See the
  [security policy](https://github.com/dannymcc/may/blob/main/SECURITY.md).

## [0.54.3] - 2026-12-25

This release fixes a missing permission check on fuel stations. We recommend
updating if other people have accounts on your May site. There are no database
migrations, and no configuration change is required.

### Security
- **Fuel stations.** Anyone signed in with the editor role could edit, favourite,
  delete or refresh prices for a station added by someone else. Only the person
  who added a station, or an administrator, can now change it. Everyone can still
  see all stations and use them when logging fuel (#503, #504).

### Changed
- **Update UK Prices** on the Fuel Stations page now refreshes only the stations
  you added. Administrators still refresh every station, and scheduled refreshes
  still cover them all (#504).
- The favourite, edit and price refresh buttons are hidden on stations you cannot
  change. A star still marks a station its owner has made a favourite.

### Fixed
- Refreshing one station, or only your own, no longer delays the next scheduled
  price refresh for everyone else (#504).

## [0.54.2] - 2026-12-23

This release fixes issues found in a routine security review of May, which
included testing attacks against a private test copy. **It is not a response to
an incident: we are not aware of any breach, or of anyone using these issues.**

We still recommend updating soon, especially if other people can reach your May
site or register on it. There are no database migrations, and no configuration
change is required.

### What you will notice
- **You may have to sign in again, once.** This happens if you installed with
  Docker Compose and never set your own `SECRET_KEY`, or if you used an example
  key from May's files or documentation. Your data, passwords and API keys do
  not change.
- **Test no longer saves your SMTP settings.** It sends the test email and
  leaves your saved settings alone. Use **Save Notification Settings** to keep
  what you typed.
- **Some password reset emails show a path instead of a link.** This happens
  when the reset was requested on an address May does not know yet. Set
  `PUBLIC_URL` to always get a link.
- **Pages can stay open for longer.** Forms and buttons no longer fail on a page
  left open for more than an hour.
- **Marking a fuel station as a favourite works again**, and so does adding a
  fill-up from Home Assistant.

API keys, Home Assistant, calendar feeds and single sign-on need no changes. If
you have a script that calls May with a browser session cookie, use an API key
with the `/api/v1` routes instead. Routes that only work with a session now need
a CSRF token as well.

### What to do
1. Update May. If you see a warning about `SECRET_KEY` in the logs, May has
   ignored the placeholder and is using its own key. You can remove the
   placeholder from your configuration.
2. If you use password reset emails, set `PUBLIC_URL` to your site's address,
   for example `https://may.example.com`. With Docker Compose, download the new
   `docker-compose.yml` or add `PUBLIC_URL` to its `environment` section.
   Without it, May links to any address an administrator has used since the
   update.
3. Check whether you were using a publicly known `SECRET_KEY`. You were if you
   installed with Docker Compose and never set one, or if you set an example
   such as `change-me-in-production` or `your-secret-key-here`. The log warning
   in step 1 also tells you. If people you do not trust could reach your site,
   change passwords, regenerate API keys, and replace saved email, DVLA and
   Tessie credentials after updating.

### Strongly recommended: mutual TLS (mTLS)
We strongly recommend setting up mTLS on your reverse proxy for added security,
especially if your May site can be reached from the internet. The proxy then
turns away any device without a certificate you issued, before it reaches May's
login page or API. You still sign in to May as normal.

The [mTLS guide](https://github.com/dannymcc/may/blob/main/docs/mtls.md) has a
ready-made Caddy setup and explains how to adapt an existing proxy. Everything
that connects needs a certificate, including phones, Home Assistant and calendar
apps, so check that yours support client certificates first. mTLS is an extra
layer and does not replace this update.

### Security
- **Session signing.** Earlier `docker-compose.yml` files supplied a publicly
  known `SECRET_KEY` when none was set, which let anyone forge a sign-in,
  including an administrator's. May now ignores known placeholder keys and uses
  a generated key saved in its data folder.
- **Uploaded files.** A crafted backup could store a web page that ran as part
  of May for anyone who opened it. Restoring now accepts only the file types you
  can upload and warns you about any it leaves out. Other file types already stored are
  downloaded instead of opened, and document previews no longer trust the file
  name in a record.
- **Maintenance page.** A maintenance schedule's name could run a script when
  someone marked it complete. Names are now treated as plain text.
- **Requests from other sites.** Another website could make a signed-in browser
  change some settings, including the API key and SMTP settings. These requests
  now need a token that only May's own pages have, and session and remember-me
  cookies are marked `SameSite=Lax`.
- **Password reset links.** A forged request could make the emailed link point
  to another site. Links now use only `PUBLIC_URL` or an address an
  administrator has signed in on.

## [0.54.1] - 2026-12-23

### Fixed
- The vehicle photo editor now opens with the whole photo in view. You can
  zoom out below 100% to fit wide or tall photos without cutting off the
  edges. The preview shows the same white padding as the saved photo.

## [0.54.0] - 2026-12-22

### Added
- **Notes** and **reminders** in the REST API: list, create, read, update and
  delete both, and mark reminders completed or not completed. Completing a
  recurring reminder creates the next one, as on the web page.
  `GET /api/v1/reminder-types` lists the reminder types and recurrence units.
- Government Fuel Finder provider for UK fuel prices using OAuth client credentials, paginated forecourt/price data, caching and bounded retries (#371).
- Optional charging end dates and duration display, including overnight and multiday sessions; API, Tessie imports, exports and backups retain the end date (#380).

### Fixed
- Administrators retain access to all vehicles, including private Ungrouped
  vehicles after being removed from their sharing list (#360).
- A reminder with an extremely long lead time or early due date no longer stops
  the remaining reminder notifications from being sent.
- A zero-day reminder lead time now sends the notification on the due date,
  without falling back to the user's advance-notice setting.
- Completing a recurring reminder whose next date would exceed 31 December
  9999 no longer fails; it is completed without a next occurrence.
- Deleted note and reminder IDs are no longer reused on SQLite. Notification
  delivery preserves concurrent reminder reschedules and tolerates deletion.
- Oversized note odometer values return validation errors, and reminder
  completion timestamps explicitly identify UTC.
- API requests that send both an `Authorization` header and an `X-API-Key`
  header are checked against the same account's role as the one that makes the
  change. A lowercase `bearer` scheme is now accepted.

### Changed
- Raised the minimum Authlib version to 1.9.12.

### Upgrade
- Startup migrations add the optional charging end date and prevent reuse of
  deleted note/reminder IDs on SQLite while preserving existing records.
- Fuel Finder requires `FUEL_FINDER_CLIENT_ID` and `FUEL_FINDER_CLIENT_SECRET`.
  Without both, the existing retailer feeds remain in use. Authenticated live
  validation is pending; the integration has mocked HTTP and database tests.

## [0.53.2] - 2026-12-22

### Fixed
- Selecting a vehicle's main photo uses the chosen image directly; cropping is a separate Edit photo action (#493).
- Main photos saved outside the gallery now appear there with edit and delete controls, including existing cropped images (#493).

## [0.53.1] - 2026-12-21

### Added
- Fuel Logs shortcuts on vehicle cards and vehicle detail pages open the log with that vehicle selected (#491).

## [0.53.0] - 2026-12-20

### Added
- Vehicle photo editor with square cropping, zoom, touch repositioning, rotation, reset, and keyboard positioning.
- Crop an existing main photo, prepare a gallery photo as the main image, or crop a new upload from the vehicle form or detail page. Previously saved originals remain in the gallery.
- Editor controls and errors translated into all supported languages; cropper assets are served locally.
- Optional Caddy mTLS deployment with verified client certificates, no published backend port, HTTPS-only cookies, and self-hosting instructions.

### Fixed
- German MOT expenses now appear as “Hauptuntersuchung / TÜV-Gebühren”, and inspection reminders as “Hauptuntersuchung (TÜV)” (#488). Existing category IDs and expense records are preserved.

## [0.52.1] - 2026-12-19

### Added
- Quick meter readings on vehicle cards and vehicle details, saved for today with one field.

### Changed
- Square vehicle photo frames show the full image on cards and vehicle details.
- Garage selection stays in the vehicle list tabs instead of repeating above every page.
- Vehicle card quick links use two columns with single-line labels on narrow displays.
- Tablet navigation uses the compact menu, and photo uploads fit narrow screens.

## [0.52.0] - 2026-12-15

### Added
- A **Statistics** page per vehicle, opened from the vehicle page, with
  detailed fuel, cost and distance figures for all time, the last 12 months,
  this year, any year or a custom range: average, lowest, highest and latest
  consumption, fuel price, fill-up interval, volume and cost; monthly and
  cumulative costs by category; cost per day and per distance; largest
  expenses; monthly distance and estimates; a year-by-year table; and fuel
  stations used. Contributed by
  [@szentedaniel](https://github.com/szentedaniel).
  ([#481](https://github.com/dannymcc/may/pull/481))
- **Documents** can be searched by title, description, file name, reference
  number, type or vehicle, and PDFs, images, text and CSV files can be viewed
  in the browser instead of downloaded, with a PDF preview on the document
  page. Contributed by [@gwenvador](https://github.com/gwenvador).
  ([#471](https://github.com/dannymcc/may/pull/471))
- A **flat discount** on a fill-up, such as a loyalty-card reward, alongside
  the discount per unit. It comes off the total after the per-unit discount
  and is added back when the unit price is worked out from the total. It is
  in the API, CSV import and export, JSON export and backups.
  ([#416](https://github.com/dannymcc/may/issues/416))
- Fill-ups **paid in another currency**: the full fuel form takes the
  currency code, the exchange rate and the amounts as paid, converts them into
  your own currency and keeps the original total, currency and rate, shown
  under the fill-up's cost. Also in the API, exports and backups.
  ([#417](https://github.com/dannymcc/may/issues/417))
- Web addresses in notes and descriptions (vehicles, expenses, documents,
  maintenance, notes, trips, tyres, parts, reminders, readings and the
  timeline) are clickable links that open in a new tab.
  ([#395](https://github.com/dannymcc/may/issues/395))
- **MOT** and **Service** expense categories. ([#385](https://github.com/dannymcc/may/issues/385))
- Sort the Expenses table by any column. Editing or deleting an expense
  returns to the list with the same filters and order. ([#421](https://github.com/dannymcc/may/issues/421))
- An optional **Recurring maintenance** section on the expense form marks a
  maintenance schedule as done or creates a new one from the expense, so a
  service is no longer entered twice. ([#478](https://github.com/dannymcc/may/issues/478))
- For UK vehicles, refreshing the DVLA details keeps an **MOT due** reminder
  on the MOT expiry date. ([#386](https://github.com/dannymcc/may/issues/386))
- EV charging: the price per kWh is worked out from the total cost when only
  the total is entered; each session shows an estimated consumption since the
  previous charge from the drop in state of charge and a new **usable battery
  capacity** on the vehicle; and previously used networks are suggested.
  ([#420](https://github.com/dannymcc/may/issues/420))
- Charging locations used before are suggested and fill in their network,
  charger type and price, and a **Duplicate** action starts a new session
  from an existing one. ([#382](https://github.com/dannymcc/may/issues/382))
- **Trailer** and **Caravan** vehicle types and a **No fuel** option, which
  hides fuel logs and charging for the vehicle and refuses them in the forms,
  API, imports and Home Assistant. ([#398](https://github.com/dannymcc/may/issues/398))
- Vehicle cards show the latest odometer reading and quick buttons to log
  fuel, charging, an expense, a trip or a reminder; garages are switched with
  tabs, and an **Add Garage** button sits beside **Add Vehicle**.
  ([#482](https://github.com/dannymcc/may/issues/482))

### Fixed
- Monthly, quarterly, six-monthly and yearly recurring expenses and
  month-based maintenance schedules no longer slide off their day after a
  short month: a schedule on the 31st now runs 28 Feb, 31 Mar, 30 Apr rather
  than staying on the 28th, and one started on 29 February returns to the
  29th in a leap year. Contributed by
  [@Mohith-Kumar28](https://github.com/Mohith-Kumar28).
  ([#469](https://github.com/dannymcc/may/pull/469))

### Dependencies
- Authlib, used for single sign-on, now requires 1.9.11 or later.
  ([#483](https://github.com/dannymcc/may/pull/483))

### Upgrade compatibility
- Two automatic additive migrations add nullable columns to fuel logs: the
  flat discount, and the original currency, exchange rate and original total.
  Existing fill-ups are unchanged and API clients and backups that omit the
  new fields are still accepted. Charging sessions, expenses and vehicles need
  no data conversion: the usable battery capacity uses an existing column and
  is blank until set. Consumption figures on the vehicle page are unchanged; the
  Statistics page reuses the same full-tank spans. Existing recurring
  expenses pick up the corrected day from their start date at their next
  due date.

## [0.51.0] - 2026-12-13

### Added
- Filter the Expenses table by vehicle, category, and description from the column headers. Filters combine within the selected garage, persist in the URL, and also update vendor totals. Clear filters restores the full list (#479).

### Upgrade compatibility
- No database migration or data conversion is required. Existing expense records and garage permissions are preserved.

## [0.50.0] - 2026-12-12

### Added
- Partial and missed charge flags for EV sessions, including optional API fields and JSON/ZIP/CSV backup and import support (#413). State-of-charge percentages remain optional; the usual reference level need not mean a full battery.

### Fixed
- EV consumption now uses completed intervals between reference charges. Partial energy accumulates until the next reference; trailing partials leave the completed average unchanged. Missed charges and incomplete readings exclude the affected interval, while valid intervals before and after remain usable.
- Use recorded start times for same-day charging chronology; mixed timed/untimed sessions and tied times exclude ambiguous intervals. Date-only history retains odometer ordering.
- Exclude the opening charge's energy from the measured driving interval. Derived consumption figures can change to correct this error; recorded energy, costs, readings and history are preserved.

### Upgrade compatibility
- Automatic additive migration adds two false-by-default annotations; no existing values or files are rewritten. Legacy API requests and old backups remain accepted. Existing annotations are preserved when an old backup is merged or an older form/API client edits other fields.

## [0.49.2] - 2026-12-12

### Fixed

- Cumulative mileage charts now space readings by elapsed time, so multi-year
  gaps and readings clustered within a few days have the correct proportions.
  Date labels and tooltips use UTC dates consistently across timezones. (#461)
- An empty cumulative view now displays the existing no-readings message when
  weekly/monthly estimates are available. Single-reading views retain a useful
  date range. Weekly/monthly calculations and all recorded data are unchanged.

### Upgrade

- Chart rendering only: no database migration, data conversion or new chart
  dependencies. Includes the v0.49.1 notification SSRF fix and security policy.

## [0.49.1] - 2026-12-12

### Security

- Fixed authenticated SSRF through user-selected ntfy URLs, including test
  notifications and saved reminder settings. Notification delivery now checks
  DNS answers, connects only to checked addresses and does not follow redirects.
  The same transport protects user-configured webhooks. (#474)
- Public ntfy topics, public HTTP(S) receivers and HTTPS bearer tokens remain
  supported. Private LAN receivers require the existing administrator opt-in,
  `ALLOW_SELFHOSTED_WEBHOOK=1`. Loopback, link-local and reserved destinations
  remain blocked. Configure the final receiver URL directly; notification
  requests do not use environment HTTP(S) proxies.
- Added `SECURITY.md` and README instructions for reporting vulnerabilities via
  GitHub issues, without personal contact details.

### Upgrade

- No database migration or changes to stored vehicle data, files or notification
  preferences. Existing unsafe destinations remain stored but are refused when
  sending. Operators of trusted LAN receivers should review the opt-in above.

## [0.49.0] - 2026-12-11

### Added

- **Garages** for shared household and work groups. Owners and app admins
  manage membership, with read-only or editor access. The garage selector
  filters dashboard totals, charts and vehicle-data lists. Existing account
  roles remain an upper limit on writes. Ownership can be transferred, and
  only an empty garage can be deleted. (#470)
- An optional **Custodian** label on a vehicle for people without a May account.
- **Mileage history** with a cumulative meter chart and weekly/monthly usage
  estimates, date filters and standalone dated readings. Daily history uses
  the highest reading across fuel, charging, trips, expenses, tires and manual
  entries. Period estimates spread observed increases evenly over the days
  between readings and exclude decreases. Manual readings contribute to the
  latest meter reading and annual mileage tracker, without altering the
  fill-to-fill consumption or running-cost distance rules. (#461)
- Download a vehicle summary as **PNG or JPEG**, alongside existing PDF reports.
  Image exports require vehicle access and are never public guest links. (#470)
- Garage grouping, custodian labels and standalone readings in JSON and ZIP
  backups. Restoring to another account creates owned garages; membership
  metadata is exported but access must be reviewed and granted manually after
  restore, preventing unintended access grants to matching local usernames.

### Security

- Garage read-only access is enforced for web and REST writes, including
  source/destination vehicle moves, imports, photos and tread records. Garage
  membership takes precedence over stored per-vehicle sharing while assigned.
- Uploaded files for garage vehicles require current garage access, including
  when using a previously known URL. Existing upload URLs for ungrouped vehicles
  retain their previous behaviour, so the default upgrade does not break file
  integrations. Configured branding remains public.
- Calendar feeds, Home Assistant alerts and reminder notifications honour
  current vehicle access after garage membership changes.

### Upgrade

- An automatic additive migration creates garage/membership/reading tables and
  adds nullable garage and custodian fields to vehicles. Existing records,
  ownership and sharing are preserved. Existing vehicles stay ungrouped and
  **All accessible vehicles** remains the default view. Moving a vehicle back
  to Ungrouped restores its stored individual sharing settings.
- No new environment variables, ports or volume mounts are required. Back up
  the data volume and any external database before updating; keep the same
  volume mounts and `SECRET_KEY`.
- Interface text is translated in all 19 locales. The image includes fonts for
  Latin, Arabic and CJK summary text.

## [0.48.1] - 2026-12-10

### Fixed

- Editing a fill-up from Fuel Logs preserves the vehicle and date filters,
  and returns to the previous list position. Back and Cancel keep the same
  context, as do edits to charging sessions opened from Fuel Logs. Clearing
  the filters or navigating to Fuel Logs afresh starts a new list.
  ([#452](https://github.com/dannymcc/may/issues/452))
- Station statistics show volume and average price paid separately for each
  fuel type or grade, so diesel and AdBlue are no longer combined. Station
  price-history rows show the station and linked fill-up volume; volumes are
  only shown for vehicles the signed-in user can access.
  ([#444](https://github.com/dannymcc/may/issues/444))
- PostgreSQL deployments using `postgresql://` or legacy `postgres://` URLs
  start with the bundled psycopg2 driver again. SQLAlchemy 2.1 changed the
  implicit driver to psycopg 3, which is not included in the Docker image.
  Explicit driver choices in database URLs are preserved.

## [0.48.0] - 2026-12-10

### Added

- **Single sign-on** through any OpenID Connect provider, such as Pocket ID,
  Authelia, Authentik or Keycloak. It is off unless `OIDC_ISSUER`,
  `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET` are set. Existing accounts are
  linked from Settings → Account & Security; options cover creating accounts
  on first sign-in, admin rights from a provider group and turning off
  password sign-in. See the README for every `OIDC_*` setting. Contributed by
  [@osmoossi](https://github.com/osmoossi).
  ([#467](https://github.com/dannymcc/may/pull/467))
- **Fuel Logs** can be filtered by vehicle and by date range, and show the
  number of fill-ups, total volume and total spent for what is listed.
  ([#452](https://github.com/dannymcc/may/issues/452))
- A **Spare Parts** expense category.
  ([#441](https://github.com/dannymcc/may/issues/441))
- Diesel fill-ups can record **HVO100** (renewable diesel) as their grade.
  HVO100 prices are filed under their own station price series, and
  consumption still counts them as diesel.
  ([#443](https://github.com/dannymcc/may/issues/443))
- The REST API can manage **tire sets**: create, update and delete sets, fit
  them to an axle and take them off, correct or delete fitting records, and
  record or correct tread readings. Writes follow the same rules as the Tires
  page and need an account allowed to change tires. A new `409 conflict` error
  covers requests that clash with a record's state, such as fitting a set
  that is already fitted. See `/api/docs`.
  ([#458](https://github.com/dannymcc/may/issues/458))
### Fixed

- Changing the vehicle when editing an expense, trip or charging session is
  now saved. Previously the choice was ignored.
  ([#460](https://github.com/dannymcc/may/issues/460))
- Records dated on the 1st of a month are counted in that month, not the one
  before, on the dashboard's Monthly Spending chart and the vehicle timeline's
  Monthly Costs chart. Contributed by
  [@mccalpink](https://github.com/mccalpink).
  ([#462](https://github.com/dannymcc/may/issues/462))
- Charging sessions on the Fuel Logs page that share a date are ordered by
  odometer. ([#457](https://github.com/dannymcc/may/issues/457))

### Security

- CSV import checks that the chosen vehicle is one you can access before
  previewing or importing. Reported and fixed by Peter Wilfahrt
  ([@p-w](https://github.com/p-w)).
  ([#459](https://github.com/dannymcc/may/pull/459))

### Changed

- SQLAlchemy 2.1 is now supported and required.
- New interface text is translated in all 19 locales.

## [0.47.3] - 2026-12-01

### Added

- Each fuel station's page shows **Your fill-ups here**: the number of
  fill-ups, total volume, total spent, average price paid and the dates
  covered, for all time or a chosen date range. Stations are shared across the
  instance, but the totals only count fill-ups on vehicles you can access that
  were saved with the station selected. The average price includes discounts.
  ([#447](https://github.com/dannymcc/may/issues/447))

### Changed

- New interface text is translated in all 19 locales.

## [0.47.2] - 2026-11-29

### Added

- A **Tires** expense category for tyre purchases, fitting and seasonal
  changeovers. Logging an expense from a Tire Change reminder now selects it.
  ([#446](https://github.com/dannymcc/may/issues/446))
- A single tyre fitting can be edited from a set's **Fitting history** on the
  Tires page: its axle, the date and reading it went on and, once it has come
  off, the date and reading it was taken off. The usual checks apply, and an
  edit cannot leave two sets fitted to the same axle.
  ([#448](https://github.com/dannymcc/may/issues/448))

### Changed

- New interface text is translated in all 19 locales.

## [0.47.1] - 2026-11-29

### Added

- Diesel fill-ups can record their grade: **Standard** or **Premium**,
  alongside the E10 and E5 petrol grades. The fuel form offers only the grades
  for the fill-up's fuel, labelled "Diesel grade" for diesel, and defaults to
  the standard grade. ([#445](https://github.com/dannymcc/may/issues/445))
- Premium diesel prices are filed under the station's premium diesel price
  series, the same one the UK price feeds use, so they no longer mix with
  standard prices. Consumption counts both grades as diesel.

### Changed

- The fill-up list shows compact grade names, such as "Diesel · Premium".
- New interface text is translated in all 19 locales.

## [0.47.0] - 2026-11-28

### Added

- Email can be sent through [Resend](https://resend.com) as an alternative to
  an SMTP server. Administrators choose the provider under Settings →
  Notifications → Notification Services and enter a Resend API key and a
  sender address on a domain verified in Resend. Reminder emails, password
  resets and test emails all use the chosen provider. SMTP remains the
  default, so existing installations are unchanged.
- **Send test email** for Resend tries the settings on the form without
  saving them and shows Resend's own error if delivery is refused, such as an
  unverified sending domain. A saved API key is never shown again; leaving the
  field blank keeps it.

### Changed

- Figures use equal-width digits, so prices, odometer readings and totals line
  up in tables and lists. ([#381](https://github.com/dannymcc/may/issues/381))
- Keyboard focus is shown with a clear ring, and links and red actions are
  easier to read in dark mode.
- **More** in the navigation is highlighted on every page it contains, the
  mobile menu marks the current page, menus can be closed with Escape, and the
  menu and icon buttons are labelled for screen readers.
- Dashboard summary cards sit four to a row on wide screens and two to a row
  on phones, which halves the scrolling on a phone.
- Charts and transitions no longer animate when the system asks for reduced
  motion.
- The README screenshots are new and use made-up demo data.
- New interface text is translated in all 19 locales, and the German, Spanish
  and Dutch strings added recently use those catalogues' formal register.

## [0.46.3] - 2026-11-28

### Added

- Petrol fill-ups can record their grade: **E10** (standard unleaded) or
  **E5** (super unleaded). The choice appears on the fuel form for petrol
  vehicles, hybrids and the petrol side of a bi-fuel vehicle, and defaults to
  E10. Older fill-ups show "Not recorded" until one is set.
  ([#268](https://github.com/dannymcc/may/issues/268))
- E5 prices are filed under the station's super unleaded price series, the
  same one the UK price feeds use, so they no longer mix with E10 prices.
  That series and the feeds' premium diesel series now have readable labels.
- The grade is shown in the fill-up list and included in the API, CSV and
  JSON exports, and backups. The API rejects unknown grades.

### Changed

- Consumption counts every grade as petrol, so mixing E10 and E5 still gives
  one petrol figure.
- Database migration: fill-ups gain an optional grade column. Migrations run
  automatically on container startup.
- New interface text is translated in all 19 locales.

## [0.46.2] - 2026-11-27

### Fixed

- "Automatically create reminder when due" on maintenance schedules now
  creates a reminder. The setting was saved but never acted on. A reminder is
  created once a schedule is within its "Remind Days Before" window, or within
  500 km or miles of its next-due reading (25 hours for hours-tracked
  vehicles). Each service cycle gets one reminder, and recording the work
  closes it. **After upgrading, the first hourly check creates reminders for
  every schedule already inside its window**, so a vehicle with overdue
  schedules may get several at once. Untick the setting on a schedule to stop
  this.
- UK fuel prices are recorded under the date the retailer's feed gives, not
  the date they were downloaded. A feed more than 7 days old is skipped and
  reported, instead of stamping months-old prices as today's.
  ([#371](https://github.com/dannymcc/may/issues/371))
- The Applegreen, Ascona Group and Esso Tesco Alliance feeds are no longer
  defaults: their certificates have expired or the feed has gone. Admins can
  still add them back in the feed override.
  ([#371](https://github.com/dannymcc/may/issues/371))
- The v1 API accepts every vehicle type the web form offers, not only car,
  van, motorbike and scooter.

### Changed

- Database migration: reminders record the maintenance schedule that created
  them. Migrations run automatically on container startup.

## [0.46.1] - 2026-11-27

### Added

- Brake Rotors/Discs, Brake Drums and Brake Shoes maintenance types.
  ([#422](https://github.com/dannymcc/may/issues/422))
- One expense can mark several maintenance schedules as performed.
  ([#387](https://github.com/dannymcc/may/issues/387))
- Help text under the full-tank checkbox explains that consumption is measured
  between full tanks. ([#436](https://github.com/dannymcc/may/issues/436))

### Fixed

- Moving a tire back to a wheel it was on earlier, with the same reading on the
  same date, is now recorded instead of being skipped as a duplicate. The
  overview previously showed the tire on the wrong wheel.
- A 100 mm tread threshold no longer blocks saving a tire set in 1/32-inch
  mode.
- Same-day fittings are ordered by odometer, so the distance on the set at
  each measurement is correct.
- A reading taken when one axle pair is replaced keeps its distance on the
  set.
- A suggested vehicle reading is cleared if the measurement date changes after
  a form error.
- Choosing a tire with no recorded position no longer inherits the previous
  tire's wheel.
- New interface text is translated in all 19 locales.

## [0.46.0] - 2026-11-27

### Added

- Optional per-tire tread-depth history. Record dated measurements in
  millimetres or thirty-seconds of an inch, with an optional odometer reading
  and wheel position. Tire identities survive rotations and replacements, and
  existing sets start with tracking disabled.
  ([#430](https://github.com/dannymcc/may/pull/430),
  [#424](https://github.com/dannymcc/may/issues/424))
- Latest readings, configurable warning and replacement thresholds, and the
  distance travelled on the fitted set at each measurement. Record several
  wheels on the tire-set form or add individual measurements, including spares.
- Tire identities, thresholds and measurement histories in JSON and full ZIP
  backups. Restore skips repeated measurements and preserves chronological
  order, including multiple readings on the same date.

### Fixed

- Tread odometer readings now count towards the vehicle's latest reading, open
  tire-set distances and the next measurement's suggested reading.
- Read-only users can open the full tread-depth history without seeing editing
  controls.
- Deleting the final measurement shows the empty-state message instead of an
  empty history widget.

### Changed

- Dependencies: `gunicorn` >= 27.0.1
  ([#431](https://github.com/dannymcc/may/pull/431)), `python-dateutil` >=
  4.0.0 ([#432](https://github.com/dannymcc/may/pull/432)), `pytest` >= 9.2.0
  ([#433](https://github.com/dannymcc/may/pull/433)) and `coverage` >= 7.17.4
  ([#434](https://github.com/dannymcc/may/pull/434)).
- New interface text is translated in all 19 locales.

## [0.45.0] - 2026-11-23

### Added

- Optional **Starting odometer** on a vehicle. When set, Total Distance and
  the cost-per-distance figures are measured from that reading rather than
  from the first logged fill-up. JSON backups carry the value.
  ([#409](https://github.com/dannymcc/may/pull/409))
- Optional net cost per km, mile or hour cards on the dashboard and vehicle
  pages, showing running costs after recorded mileage allowances. Enable
  **Show net cost per km/mi** under Settings → Units & Values.
  ([#408](https://github.com/dannymcc/may/pull/408))
- Loan Payment expense category, and a Biweekly (every 2 weeks) frequency for
  recurring expenses. (#406, [#407](https://github.com/dannymcc/may/pull/407))
- Air-conditioning service maintenance type.
  (#425, [#427](https://github.com/dannymcc/may/pull/427))
- `ALLOW_SELFHOSTED_WEBHOOK=1` lets webhooks be sent to private network
  addresses, for receivers such as n8n running beside May. Off by default;
  loopback, link-local and reserved addresses remain blocked.
  ([#391](https://github.com/dannymcc/may/pull/391))
- ARS and CLP in the currency list. (#393)
- The quick fuel shortcut is shown beside the menu button on phones. (#415)

### Fixed

- Electric vehicles no longer show a Total Distance of zero and an empty cost
  per km. Readings logged with charging sessions now count alongside fuel
  readings, and logged trips are used when neither provides a span. The annual
  mileage tracker reads charging sessions and trips as well. (#412)
- Recurring expenses are generated once per period. Every server worker ran
  the hourly scheduler, so two of them could write the same expense; the jobs
  now run in one worker and each period is claimed before it is written.
  Duplicates already created need deleting by hand. (#403)
- Upgrading on PostgreSQL no longer fails while adding new columns. Boolean
  defaults are written as PostgreSQL booleans, one rejected statement no
  longer blocks the ones after it, and the upgrade no longer waits on its own
  table locks. Verified by upgrading a 0.38.0 PostgreSQL database. (#410)
- A rejected change on the Settings page (mismatched or weak password, email
  already in use) shows its error to administrators instead of a 500, and no
  longer saves the rest of the rejected form. (#414)
- Fuel prices above 1000 per unit are accepted, for currencies such as ARS and
  CLP. The total cost and sales tax ceilings are raised to match. (#393, #396)
- Quick fuel entry works out the price per unit when both the volume and the
  total are typed in, instead of rewriting the volume to fit the remembered
  price. A total entered on its own still derives the volume. (#423)
- Charging sessions accept decimal state-of-charge values such as 74.5 and
  store them to the nearest whole percent. On some mobile browsers the form
  previously refused to submit without saying why. (#390)
- Webhook URLs are validated again at the moment a notification is sent.

### Security

- Pillow upgraded to 13.0.0, and the Docker image applies Debian security
  updates when it is built. (#419)

### Changed

- Dependencies: `werkzeug` >= 3.1.9
  ([#399](https://github.com/dannymcc/may/pull/399)), `python-dotenv` >= 1.2.4
  ([#400](https://github.com/dannymcc/may/pull/400)), `weasyprint` >= 70.0
  ([#388](https://github.com/dannymcc/may/pull/388)), `psycopg2-binary` >=
  2.9.13 ([#389](https://github.com/dannymcc/may/pull/389)) and `coverage` >=
  7.16.2 ([#401](https://github.com/dannymcc/may/pull/401)).
- SQLAlchemy is held on the 2.0 series. Version 2.1 resolves `postgresql://`
  to the psycopg 3 driver, which the image does not include.
- New interface text is translated in all 19 locales.

## [0.44.2] - 2026-09-12

### Fixed

- The vehicle dashboard's Last Odometer tile now respects the user's thousands
  separator preference: comma, period, space, or no separator. (#379)

## [0.44.1] - 2026-09-12

### Fixed

- Quick fuel entry remembers the selected vehicle's latest primary-fuel price
  and keeps the price stable while editing the total. Switching vehicles updates
  the price, or clears it when no matching history exists. AdBlue and other fuel
  types cannot supply a primary-fuel default. (#376)
- Preserve zero-price defaults, calculated zero totals, and station history for
  free fill-ups. Vehicle defaults remain limited to accessible vehicles.
- Align quick fuel form controls while retaining dark-mode colours and spacing
  between entered values and unit labels.

## [0.44.0] - 2026-09-11

### Fixed

- Missing historical fuel readings no longer dilute consumption averages.
  Existing zero readings are kept but treated as unconfirmed; entering zero
  explicitly confirms a real zero reading. Spans containing an unrecorded
  fill-up are excluded, while other valid spans remain usable. Fuel CSV and
  backup round-trips preserve this distinction. (#367)
- Editing a historical fuel log no longer replaces its reading with today's
  Tessie reading.
- Fuel lookup failures distinguish unavailable or incomplete source data from
  a station matching problem. Saved prices remain intact when feeds fail,
  non-finite prices are rejected, and ambiguous postcode matches no longer
  select an arbitrary station. The Fuel Finder API replacement remains open. (#371)

### Added

- Maintenance History, accessible from schedules and each vehicle, retains
  service snapshots across schedule edits and deletion, and includes existing
  maintenance expenses. Upgrades preserve the latest known service details;
  previously overwritten history cannot be reconstructed. (#370)
- Tire fittings can cover front, rear or all axles. Replacing one pair leaves
  the other fitted and preserves its accumulated distance. Older fittings
  retain their existing all-axles meaning. (#357)
- JSON and full backups include service history and tire fitting history,
  including axle identity. New interface text is translated in all 19 locales.

## [0.43.0] - 2026-09-10

### Added

- Fuel unit prices can be calculated from volume and total paid, including
  per-unit discounts. Manual price edits remain authoritative. (#294)
- Dashboard and vehicle category charts include fuel and charging costs. (#367)

### Fixed

- Both category charts share currency-code axis labels and tooltips. (#369)
- Numeric validation accepts locale-formatted decimals, rejects malformed
  grouping and non-finite values, and checks derived prices before persistence.
- Correct the German Charging History translation. (#366)

### Changed

- Update minimum Gunicorn to 26.2.0 and Coverage to 7.16.0. (#362, #363)
- Review all open PRs and issues as one release batch; see
  [the review record](docs/release-review-0.43.0.md) for deferred items.

## [0.42.1] - 2026-09-02

### Fixed

- Mobile list rows no longer crush the name to a single letter. On the
  Recurring Expenses list and the Upcoming Reminders row, the name sat in a
  flex row beside a right-hand cluster of metadata and action buttons that
  could not be told not to shrink, so on a phone-width screen the browser
  shrank both sides to fit and the name's ellipsis collapsed it to the first
  letter — "R..." for "Roadside Assistance", half a letter on a reminder
  title. The right-hand cluster is now pinned at its natural width, and the
  name column truncates gracefully with room rather than vanishing.
  ([#347](https://github.com/dannymcc/may/issues/347))

## [0.42.0] - 2026-09-02

### Added

- The CSV importer understands Spritmonitor.de exports. It sniffs the
  semicolon delimiter those files use, maps their columns onto fuel logs, and
  where a row gives a total and a volume but no unit price it fills the price
  in at `total / volume` rather than leaving it blank. Duplicate rows are
  detected on the fields that actually identify a fill, so re-importing the
  same export does not double up the history. Credit to LukasLJL.
  ([#346](https://github.com/dannymcc/may/pull/346))
- Recurring expenses can record a vendor. The column and the copy of it onto
  each auto-generated expense already existed, but no field on the recurring
  form ever populated it, so the vendor had to be filled in by hand after the
  event. The form now carries a vendor input, with the same known-vendor
  suggestions as the one-off expense form, and both the create and the edit
  route read it. ([#349](https://github.com/dannymcc/may/issues/349))

### Fixed

- The vehicle charts respect the currency and date-format settings. The
  Expense by Category chart drew its value axis (the x axis, the bar being
  horizontal) as bare numbers with no unit, so it was not obvious the figures
  were money; those ticks now carry the configured currency symbol. And the
  Fuel Consumption Trend and Fuel Price Trend charts labelled their date axis
  straight from the API's ISO strings, ignoring Settings > Date Format; both
  now format each label to the chosen pattern, reading it from the same source
  the rest of the page does.
  ([#359](https://github.com/dannymcc/may/issues/359),
  [#358](https://github.com/dannymcc/may/issues/358))
- The mobile navigation no longer sits in a lighter grey block in dark mode.
  Every item in the menu, the hamburger button that opens it and the desktop
  "More" dropdown carried a stray `dark:bg-gray-600` beside an already-correct
  `dark:hover:bg-gray-700`. A resting background applies at all times, so the
  colour meant for hover was painted on permanently, against a darker nav bar.
  The 28 stray classes are deleted — each had the right hover class beside it,
  so nothing had to be guessed about the intended colour — and the layout tests
  gain a nav-scoped invariant that would catch the same slip again.
  ([#347](https://github.com/dannymcc/may/issues/347))
- The "Check Now" button on Settings > About now refreshes the Current Version
  it shows. The check reported update status but left the version as rendered
  at page load, so after updating the host over SSH the page went on showing
  the old number until the browser was reloaded. The check-updates response
  now carries the display version, dev channel's "-dev+sha" suffix intact, and
  the page updates in place.
  ([#348](https://github.com/dannymcc/may/issues/348))
- The Hungarian catalogue addresses the reader informally throughout. Hungarian
  distinguishes formal from informal address and the shipped catalogue used
  both: everything predating the bulk fill in #340 was informal, but a handful
  of the strings that fill added were written formal, and the trip templates
  strapline managed both registers in one sentence. Twenty-eight msgstrs are
  rewritten to the informal register the catalogue had already settled on.
  Register only — no wording otherwise changes.
  ([#350](https://github.com/dannymcc/may/issues/350))
- Six further Hungarian corrections, taken from #339 and applied against the
  catalogue as it now stands: the missing accent on "Kilometres (km)", the
  "toppic-ot" typo in the ntfy hint, "SMTP Host" translated rather than left
  as an English loanword, the "/" convention the catalogue already used for
  "Cost per kWh" extended to its neighbours, and one word for the instrument
  across the Odometer family — "Last Odometer" had been the mileage covered
  rather than the reading on the dial. #339's change of the bare msgid
  "Registration" is deliberately not carried over: since #342 that string
  carries the registration fee only, not the plate. Credit to burgatshow.
  ([#352](https://github.com/dannymcc/may/issues/352))

### Changed

- Minor corrections to the German catalogue: "Schnelladung" reads "DC
  Schnelladung", and a few multi-line entries were unwrapped (gettext
  concatenates the adjacent literals, so the msgids are unchanged). Credit to
  solluh. ([#361](https://github.com/dannymcc/may/pull/361))
- The nine other catalogues filled by #340 (de, fr, es, it, pt, nl, pl, cs and
  ru) were audited for the same formal/informal break as the Hungarian one and
  found consistent, so no msgstr needed correcting. Tests now record the
  register each catalogue settled on and fail if a future bulk fill introduces
  the other one, checking imperative conjugation as well as address pronouns
  for the pro-drop languages.
  ([#351](https://github.com/dannymcc/may/issues/351))

## [0.41.4] - 2026-08-26

### Changed

- Compiled translation catalogues (`app/translations/*/LC_MESSAGES/messages.mo`)
  are treated as build artefacts instead of tracked files. Git cannot merge a
  compiled catalogue, so two translation contributions touching the same
  language conflicted unresolvably, and a committed binary could drift from the
  `.po` the interface is meant to be showing. The `.po` files remain the tracked
  source; the container image compiles them during the build, the test suite
  compiles them before collection, and the app rebuilds any catalogue that is
  missing or older than its source on startup. Translation pull requests should
  now carry the `.po` only. Anyone running from a source checkout can build them
  explicitly with `pybabel compile -d app/translations`.
  ([#344](https://github.com/dannymcc/may/issues/344))

## [0.41.3] - 2026-08-26

### Fixed

- The number-plate label on the vehicle detail page no longer shares a
  translatable string with the "Registration" expense category (the
  registration/road-tax fee). The label is now "Registration plate" with its
  own catalogue entry, translated in the plate sense for all 19 shipped
  languages — German now reads "Kennzeichen" rather than "Registrierung",
  Czech "Registrační značka" rather than "Registrace", and so on. The expense
  category keeps its existing wording and translations.
  ([#342](https://github.com/dannymcc/may/issues/342))

## [0.41.2] - 2026-08-25

### Fixed

- More labels that never reached a translator are now translated: the import
  rows on Settings > Import / Export (the Hammond, Clarkson, Fuelly, Drivvo and
  CSV descriptions with their Import/Soon buttons), the reminder due-date
  caption ("Due today", "In N days" and the rest), and the vehicle timeline's
  "Fuel: N L" / "Charging: N kWh" titles. Strings that were already wrapped but
  had never been extracted — Role, Photos, "No photos yet.", "Restore May
  Backup" and the whole Tires page — now have catalogue entries as well, filled
  in for all 19 shipped languages.
  ([#340](https://github.com/dannymcc/may/issues/340))
- The times-used caption on Fuel Stations is a single translatable string with
  the count in it (`Used %(count)dx`) rather than a translated word followed by
  a bare number, so a locale can put the count first — Hungarian needs "180x
  használt", which the old two-piece wording made impossible.
  ([#340](https://github.com/dannymcc/may/issues/340))

### Changed

- The README's "Improving Translations" steps now say to recompile the
  catalogue with `pybabel compile -d app/translations` and to include the
  `.mo` in the pull request; the app reads the compiled file, so a `.po` edit
  on its own has no effect.

## [0.41.1] - 2026-08-25

### Changed

- Dependencies: `python-dotenv` >= 1.2.3
  ([#336](https://github.com/dannymcc/may/pull/336)) and `gunicorn` >= 26.1.0
  ([#337](https://github.com/dannymcc/may/pull/337)).

## [0.41.0] - 2026-08-25

### Added

- Each fill-up of a dual-fuel vehicle can record the **distance run on this
  fuel** since the last fill-up of it, entered in the vehicle's own unit. The
  odometer alone cannot say which miles were run on which fuel, so this is the
  only way to work out a consumption figure for a stretch of history in which
  both fuels were used. The field appears only for vehicles that genuinely burn
  two fuels.
- The fuel type and the distance attributed to it are included in the CSV and
  JSON exports and in backups, so a dual-fuel history survives a restore, and
  both `fuel_type` and `fuel_distance` can now be set on a fill-up over the REST
  API as well as read. ([#221](https://github.com/dannymcc/may/issues/221))

### Fixed

- A dual-fuel vehicle — a petrol car converted to run on LPG, say — now gets a
  separate average consumption for each fuel on its vehicle page, instead of
  one figure that mixed petrol litres and LPG litres over the same odometer
  span and so described neither.

  This is a visible change for dual-fuel vehicles: a stretch of history where
  both fuels were used will explain that the figure cannot be worked out,
  rather than showing an average derived from the wrong distance. To restore
  the figure, edit those fill-ups and enter the distance run on that fuel
  since the previous fill-up of it. Only stretches that actually mix the two
  fuels are affected — a car converted to LPG last year keeps its ordinary
  figures for the years it ran on petrol alone — and everything else on the
  page (totals, spend, price history and the per-fill-up records) is
  unchanged. Vehicles running a single fuel are unaffected, as are diesels
  tracking AdBlue, which propels nothing.
  ([#221](https://github.com/dannymcc/may/issues/221))

## [0.40.0] - 2026-08-25

### Changed

- The last places that still described an hour-metered vehicle's readings as a
  distance now follow the vehicle, completing the work started in #282. The
  trip and charging forms ask for engine hours rather than an odometer
  reading, as the fuel, expense, note, tyre and allowance forms already did,
  and the remaining forms now change the word as well as the unit beside it.
  The CSV exports state each row's own unit, so a tractor's engine hours are
  no longer filed under a distance heading alongside the cars, and the Home
  Assistant endpoints report the unit the reading is actually in. Totals that
  span both kinds of vehicle — the dashboard and the trip summaries — say
  "mixed units" instead of adding engine hours to miles and labelling the sum
  as a distance. Distance-metered vehicles are unchanged throughout.
  ([#324](https://github.com/dannymcc/may/issues/324))

## [0.39.0] - 2026-08-25

### Added

- A maintenance schedule for a vehicle tracked in engine hours is now set in
  hours — "every 250 hours" — rather than in kilometres or miles. The only
  reading-based intervals on offer were distances, and the next-due reading
  was worked out by running that distance through the km/mi conversion before
  adding it to a figure that was in hours, so a tractor could never be
  serviced to anything sensible. The km and miles boxes are hidden for such a
  vehicle and shown again for any other, before any script runs.
  ([#282](https://github.com/dannymcc/may/issues/282))

### Fixed

- Readings on an hours-tracked vehicle, and every figure derived from them,
  are labelled in hours rather than in distance: "h" beside a reading,
  "L / h" for consumption, "Cost per h", "kWh / 100 h", and "Engine hours"
  rather than "Odometer" on the maintenance form. The figures have been right
  since 0.36.1; only the labels beside them still said "mi" or "L/100km".
  Fuel, expenses, notes, tyres, mileage allowance, the vehicle page, the
  maintenance list, the calendar feed and the PDF report all follow the
  vehicle's own unit now. The trip and charging forms, and the timeline on the
  vehicle page, still label the reading with the account's distance unit, as
  they do for every vehicle.
  ([#282](https://github.com/dannymcc/may/issues/282))

- "Due soon" for a maintenance schedule on an hours-tracked vehicle means
  within 25 engine hours rather than within 500, which had put every such
  service permanently in the amber.
  ([#282](https://github.com/dannymcc/may/issues/282))

- The next-due reading in the maintenance list is labelled with the owning
  vehicle's unit rather than the account's distance preference, which was
  also wrong for any vehicle whose own odometer unit differed from it.
  ([#282](https://github.com/dannymcc/may/issues/282))

## [0.38.2] - 2026-08-25

### Changed

- Charging sessions logged on the same date are now listed in odometer order,
  the highest reading first, rather than in whatever order the database
  returned them — the same fix #325 made for trips. A session's date carries no
  time of day, so several charges on one day could appear out of sequence,
  which is easy to hit on a plug-in hybrid. The list is still ordered by date,
  most recent first. A session with no odometer recorded has nothing to order
  by, so it is left wherever the database puts it within that date.
  ([#329](https://github.com/dannymcc/may/issues/329))

## [0.38.1] - 2026-08-24

### Fixed

- The "L/100km" and "km/L" choices in Settings > Units & Values were the two
  options #310 missed: still hard-coded English, so they stayed as written
  whatever language was selected. They now go through the catalogues, which
  lets locales use their own convention — Hungarian, for instance, spaces the
  unit as "L/100 km". Translations are filled in for all shipped languages.
  ([#328](https://github.com/dannymcc/may/issues/328))

### Changed

- The test suite no longer emits thousands of deprecation warnings. The causes
  are fixed rather than silenced: a shared `app.utils.utcnow()` replaces
  `datetime.utcnow()` throughout (still naive UTC, matching every stored
  column), primary-key lookups use `db.session.get()` and `db.get_or_404()`
  instead of the legacy 1.x query API, and the deliberate user/vehicle foreign
  key cycle is marked `use_alter`. Behaviour is unchanged; a real failure is now
  legible in the CI log. ([#302](https://github.com/dannymcc/may/issues/302))
- README: the sales tax notes now say that quick entry mode does not ask for
  tax, so a fill-up logged that way leaves the yearly total short until the log
  is edited.

## [0.38.0] - 2026-08-24

### Added

- Fuel logs can record the sales tax paid on a fill-up — VAT, GST/HST/PST or
  whichever applies locally — entered as the amount on the receipt and counted
  as part of the total cost, not added to it. Where a jurisdiction charges more
  than one tax, enter the sum. The fuel log list totals the tax by calendar
  year and shows each fill-up's share under its cost, and the amount is
  included in the vehicle PDF report, the CSV and JSON exports, backups, CSV
  imports and the REST API.
  ([#225](https://github.com/dannymcc/may/issues/225))

### Fixed

- Adding a fuel log with an invalid number in any field returned a server error
  instead of the validation message: the handler tried to re-render a template
  that does not exist. It now returns to the form with the message shown.

## [0.37.0] - 2026-08-24

### Changed

- Trips logged on the same date are now listed in odometer order, the highest
  reading first, rather than in whatever order the database returned them. A
  trip's date carries no time of day, so several journeys on one day could
  appear out of sequence and the reading on the top row would not be the
  vehicle's latest — easily missed on a phone. The list is still ordered by
  date, most recent first.
  ([#325](https://github.com/dannymcc/may/issues/325))

## [0.36.1] - 2026-08-24

### Fixed

- A vehicle set to track engine hours has its readings treated as hours rather
  than as a distance. Its consumption is worked out in litres per hour, its
  running cost per hour, and a charged machine's energy use per 100 hours;
  none of those figures change any more when the vehicle's (distance-only)
  odometer unit is switched between km and miles, which used to scale 50
  engine hours into 80.5 as though they were miles. Vehicles tracked by
  mileage are unaffected. The labels shown alongside these figures still read
  in distance terms and are being corrected separately.
  ([#323](https://github.com/dannymcc/may/issues/323))

### Changed

- A vehicle's tracking unit can no longer be changed once anything has been
  logged against its odometer. Switching it would have reinterpreted every
  existing reading — 50 miles becoming 50 engine hours — so the rest of the
  edit saves and that one field is refused with a message.
  ([#323](https://github.com/dannymcc/may/issues/323))

- The README documents the tracking unit, including the note that the figures
  for an hours-tracked vehicle are correct while the labels beside them still
  read in distance terms. The API documentation says the same about
  `total_distance` and `average_consumption`, and that the tracking unit is
  neither exposed nor settable over the API.
  ([#323](https://github.com/dannymcc/may/issues/323))

- The vehicle response example in the API documentation includes
  `secondary_fuel_type`, which the API has returned since 0.36.0.

## [0.36.0] - 2026-08-24

### Added

- "AdBlue/DEF" is offered as a secondary fuel type, so the fluid a diesel
  tracks alongside its fuel can be named rather than logged as "Other". It
  counts as no tailpipe CO2, being an exhaust additive rather than a fuel.
  ([#319](https://github.com/dannymcc/may/issues/319))

- The Fuel Logs table shows the fuel type of each entry.
  ([#319](https://github.com/dannymcc/may/issues/319))

- Fuel logs returned by the REST API now carry a `fuel_type` field, and each
  point of the vehicle stats consumption series is labelled with the fuel it
  belongs to. Fuel type remains read-only over the API: a log created there
  takes the vehicle's own fuel type.
  ([#319](https://github.com/dannymcc/may/issues/319))

### Fixed

- Fuel consumption is now worked out per fuel type, so an AdBlue refill logged
  against a diesel no longer inflates that diesel's L/100km. The previous
  full-tank lookup, the litres counted in between and the consumption average
  all consider one fuel at a time, and the Fuel Consumption Trend draws a
  separate labelled line for each. Logs recorded before the fuel type selector
  existed count as the vehicle's own fuel type.
  ([#319](https://github.com/dannymcc/may/issues/319))

## [0.35.3] - 2026-08-24

### Fixed

- An empty `.secret_key` file in May's data folder no longer leaves every
  worker process signing sessions with a key of its own, which showed up as
  forms — creating a user, say — being refused with "The CSRF session token is
  missing" or doing nothing at all. May now fills in a key file that exists but
  holds nothing, instead of leaving it as it found it.
  ([#315](https://github.com/dannymcc/may/issues/315))

## [0.35.2] - 2026-08-24

### Fixed

- Running without `SECRET_KEY` set no longer bounces you back to the login page
  on every page change. May now generates a key on first start and saves it to
  `.secret_key` in its data folder, so all of its worker processes sign
  sessions with the same key and logins survive a restart. Setting `SECRET_KEY`
  yourself still takes precedence, and if the key file cannot be written May
  starts as before with a warning.
  ([#317](https://github.com/dannymcc/may/issues/317))

### Changed

- The README's configuration section notes that the supplied
  `docker-compose.yml` passes a placeholder `SECRET_KEY`, so Compose users get
  that rather than a generated key until they set or remove it.

## [0.35.1] - 2026-08-24

### Fixed

- Several pages ran off the right-hand side on a phone. The rows of action
  buttons at the top of the vehicle, trips, stations and document pages now
  wrap onto a second line instead of dragging the page wider than the screen,
  and the tyre fitting history, expenses spend-by-vendor, user management and
  backup preview tables scroll sideways like every other table rather than
  overflowing or being clipped.
  ([#314](https://github.com/dannymcc/may/issues/314))

## [0.35.0] - 2026-08-24

### Changed

- Deleting a fuel log accepts the same `return_to=vehicle` parameter the new
  and edit fuel routes take, so the vehicle page now says where it wants to be
  sent back to rather than relying on the default. The older `next` parameter
  still works exactly as before, so existing links and bookmarks are
  unaffected. ([#312](https://github.com/dannymcc/may/issues/312))
- The README's fuel logs section says where deleting a log leaves you.

## [0.34.1] - 2026-08-24

### Fixed

- The Date Format, Distance, Volume and Fuel Consumption choices in Settings >
  Units & Values are now translated. They were hard-coded English, so they
  stayed in English whatever language was selected — obvious on a non-Latin
  catalogue. Translations for the new labels are filled in for all shipped
  languages. ([#310](https://github.com/dannymcc/may/issues/310))
- The Hungarian catalogue was marked fuzzy in its header, so `pybabel compile`
  skipped it and its `.mo` file could not be rebuilt in place. The marker is
  gone and the catalogue compiles with the rest.

### Changed

- The distance option in Settings reads "Kilometres (km)", matching the
  per-vehicle odometer picker and reusing its existing translations.

## [0.34.0] - 2026-08-24

### Added

- Outstanding reminders now carry a "Log expense" action. It opens the expense
  form pre-filled with the reminder's vehicle, title and a matching category;
  saving the expense completes the reminder and schedules its next occurrence.
  The cost is entered at that point rather than stored on the reminder, so fees
  that change between payments stay accurate.
  ([#296](https://github.com/dannymcc/may/issues/296))

### Changed

- The reminders list and the expense form now complete a reminder through the
  same code, so both roll a recurrence forward identically and keep the
  duplicate guard added for [#232](https://github.com/dannymcc/may/issues/232).
- The README's reminders section describes the new action.

## [0.33.2] - 2026-08-24

### Fixed

- Saving an expense, fuel log or note no longer always lands on the vehicle
  page. Each now returns to its own list, so several entries can be added one
  after another. Starting from a vehicle page still returns you to that
  vehicle, as before. ([#283](https://github.com/dannymcc/may/issues/283))

### Changed

- The README describes where saving a fuel log, note or expense leaves you.
- Tests cover both directions for expenses, fuel logs and notes: adding or
  editing from a list returns to that list, and doing the same from a vehicle
  page returns to the vehicle.

## [0.33.1] - 2026-08-23

### Fixed

- Hungarian can now be chosen. The translation contributed by
  [@burgatshow](https://github.com/burgatshow) in
  [#290](https://github.com/dannymcc/may/pull/290) is now complete, but the
  language code was never added to the list the settings picker and Babel read
  from, so it did not appear in Settings and was never negotiated for browsers
  asking for it. ([#300](https://github.com/dannymcc/may/issues/300))

### Changed

- The supported languages table in the README now lists Hungarian, and the
  README explains that a new catalogue must also be registered in `LANGUAGES`
  before it can be selected.
- A test checks that every translation catalogue shipped in
  `app/translations/` is listed in `LANGUAGES` and that every listed language
  has a compiled catalogue behind it, so the two cannot drift apart again.

## [0.33.0] - 2026-08-23

### Added

- Tire sets. A vehicle can now own several sets of tires — summer, winter,
  all-season — each with its type, size, purchase date, purchase odometer and
  cost. Putting a set on or taking it off records the date and the odometer
  reading, and the distance covered on each set is the sum of every period it
  spent fitted, counting up to the vehicle's latest reading while the set is
  still on. Fitting a set takes whichever set is on the vehicle off at the
  same reading, so a seasonal swap is one action. Sets can be retired when
  worn out or sold, and the area can be hidden from the menu like the others.
  ([#293](https://github.com/dannymcc/may/issues/293))
- An expenses-by-category chart on each vehicle page, breaking that vehicle's
  spending down the way the dashboard chart does for the fleet as a whole. It
  sits with the other vehicle charts, remembers whether it was collapsed, and
  is shown for electric vehicles as well. Vehicles with no expenses recorded
  do not show it. ([#287](https://github.com/dannymcc/may/issues/287))

## [0.32.0] - 2026-08-23

### Added

- User roles. Each account now carries a role that an administrator sets when
  creating or editing the user: Editor (full access, the default and what
  every existing account keeps), Contributor (may record fuel fill-ups and
  charging sessions, everything else read-only) or Viewer (may see the data
  but change nothing). Administrators are unaffected and always have full
  access. The rules are applied to the web interface, the REST API and the
  Home Assistant endpoints alike, and controls the account cannot use are
  hidden rather than left to fail. What an account can see is unchanged and
  still follows vehicle ownership and sharing.
  ([#285](https://github.com/dannymcc/may/issues/285))
- Notes and attachments on the vehicle timeline. Each timeline entry now shows
  the note recorded against it, and fuel logs and expenses list their
  attachments as links, so the timeline can be read without opening every
  entry in turn. ([#284](https://github.com/dannymcc/may/issues/284))

### Fixed

- An odometer recorded against an expense, such as the reading taken at an oil
  change, now counts towards the vehicle's latest odometer. Previously only
  fuel logs, trips and charging sessions were considered, so registering
  maintenance left the last reading unchanged.
  ([#286](https://github.com/dannymcc/may/issues/286))

### Changed

- The API documentation page now describes what an API key may do under each
  role, and lists the `permission_denied` error code alongside `forbidden`.

## [0.31.0] - 2026-08-23

### Added

- Fuel level on trips. A trip can now record the fuel gauge reading at each
  end, as a percentage of a full tank, alongside the odometer readings. Where
  the vehicle has a tank capacity set, May works out the fuel used on the trip
  from the two readings and shows it on the trip list and while the trip is
  being logged, giving a per-trip picture of consumption rather than only one
  per fill-up. Both readings are optional, are carried in the API, CSV import
  and export, and the backup. ([#273](https://github.com/dannymcc/may/issues/273))

### Changed

- The README feature list now mentions trip logging, which was missing from it.

## [0.30.0] - 2026-08-23

### Added

- Restoring a May backup. Settings → Integrations → Import Data now has a
  "Restore May Backup" option that accepts both the JSON export and the full
  backup ZIP produced by the export page, so data can be moved from an old
  instance into a new one. Documents, attachments and vehicle images come
  across from a full backup ZIP; a JSON export carries the records only.
  The restore always merges into the signed-in account: nothing is deleted or
  overwritten, and records already present are skipped rather than duplicated.
  A preview showing exactly what will be added is displayed before anything is
  written. ([#265](https://github.com/dannymcc/may/issues/265))
- A photo gallery for vehicles. The vehicle page has a "Photos" section that
  takes as many photos as you like, several at a time; any of them can be made
  the main photo shown on the dashboard and vehicle list, and the header image
  steps through the rest with left and right arrows. Photos are stored as
  attachments against the vehicle, so they are already covered by the full
  backup export. Deleting a vehicle removes its photos; deleting the main one
  falls back to another photo, or clears the image if none are left.
  ([#147](https://github.com/dannymcc/may/issues/147))

### Changed

- Saved fuel stations now remember which forecourt a live price feed matched
  them to, rather than re-deriving it from postcode and address on every
  refresh. A station therefore keeps reporting the same forecourt after its
  postcode is edited, and a forecourt that drops out of the feed is reported as
  unmatched instead of quietly resolving to a different one. This is
  groundwork for the Tankerkönig integration; live German prices are not
  available yet. ([#155](https://github.com/dannymcc/may/issues/155))

### Fixed

- Hybrid fill-ups no longer appear as a "hybrid" series in the fuel station
  price charts. Hybrid is how a vehicle is driven, not what goes in the tank,
  so a fill-up is now recorded against petrol by default; the fuel type
  selector on the fuel form is offered for hybrids and plug-in hybrids so
  diesel hybrid owners can pick diesel instead. Changing a saved log's fuel
  type now moves its price history row to match. Existing price history is
  left as it stands. ([#268](https://github.com/dannymcc/may/issues/268))

## [0.29.0] - 2026-08-23

### Added

- UK fuel prices. Admins can switch on the government fuel price feeds in
  Settings → Integrations → UK Fuel Prices; saved stations are then matched to
  forecourts by postcode and their prices recorded, feeding the existing price
  history and Cheapest Fuel screens. Refreshes run every six hours in the
  background, or on demand with the "Update UK Prices" button on the Fuel
  Stations page or a station's price history. No API key is needed, and the
  retailer feed list can be overridden.
  ([#258](https://github.com/dannymcc/may/issues/258))
- The vehicle PDF report lists the vehicle's parts and consumables, with type,
  specification, quantity and part number, alongside the existing
  specifications, fuel logs and expenses. Vehicles with no parts recorded are
  unchanged. ([#235](https://github.com/dannymcc/may/issues/235))

## [0.28.0] - 2026-08-23

### Added

- Vehicle PDF reports can now include receipt images. The vehicle page has a
  "PDF + Receipts" button alongside the existing "PDF" one; it appends the
  images attached to the fuel logs and expenses in the report. Anything that
  cannot be inlined — a PDF scan, a missing file, or one that would push the
  report past the 20 MB image budget — is listed at the end of the report
  rather than dropped silently.
  ([#219](https://github.com/dannymcc/may/issues/219))
- Expenses accept more than one receipt. Select several files when adding or
  editing an expense, and the expandable row in the expense list links to each
  one. Files rejected for an unsupported extension are now reported rather than
  dropped silently. ([#234](https://github.com/dannymcc/may/issues/234))
- API v1 endpoints for trips and charging sessions: list, create, read, update
  and delete under `/api/v1/vehicles/{id}/trips`, `/api/v1/trips/{id}`,
  `/api/v1/vehicles/{id}/charging` and `/api/v1/charging/{id}`, plus
  `/api/v1/trip-purposes` and `/api/v1/charger-types`. Documented at `/api/docs`.
  ([#295](https://github.com/dannymcc/may/issues/295))
- Dashboard charts label their value axis with your currency, and tooltips show
  it too. ([#289](https://github.com/dannymcc/may/issues/289))
- Initial Hungarian translation files, contributed by
  [@burgatshow](https://github.com/burgatshow). Hungarian is not yet offered in
  the language picker while the remaining strings are filled in.
  ([#290](https://github.com/dannymcc/may/pull/290))

### Fixed

- `.env` settings were silently ignored. `config.py` now loads the `.env` file
  sitting next to it before reading the environment. Real environment variables
  still take precedence, so Docker deployments are unaffected.
  ([#297](https://github.com/dannymcc/may/issues/297))
- Deleting an entry from the fuel log bounced you to the vehicle page; it now
  leaves you where you were. ([#298](https://github.com/dannymcc/may/issues/298))

### Changed

- The expense list loads attachments in a single query rather than one per row.
- README and `.env.example` corrected: the real defaults for `DATABASE_URL` and
  `UPLOAD_FOLDER` are inside the application directory, the `sqlite:///` versus
  `sqlite:////` distinction is spelled out, and there is a note that `.env` does
  not drive those two keys under Docker Compose.
- The supported languages table in the README now lists Arabic, Czech, Russian
  and Turkish, which were already available in the app.
- Dependencies: `psycopg2-binary` >= 2.9.12
  ([#280](https://github.com/dannymcc/may/pull/280)), `coverage` >= 7.15.4
  ([#288](https://github.com/dannymcc/may/pull/288)), and `actions/setup-python`
  bumped from 6 to 7 in CI ([#263](https://github.com/dannymcc/may/pull/263)).
