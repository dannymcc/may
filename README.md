<div align="center">
  <img src="app/static/icons/icon-192x192.png" width="88" alt="">
  <h1>May</h1>
  <p><strong>Your vehicles. Your data. Your garage.</strong></p>
  <p>Track fuel, EV charging, expenses and maintenance on your own server.<br>
  See what each vehicle costs to run and when it’s due for a service.</p>

  <p>
    <a href="screenshots/vehicles.webp">
      <img src="screenshots/vehicles.webp" width="100%" alt="May’s Vehicles page showing photos, costs and mileage for a Mazda MX-5, a Triumph Bonneville and a Volkswagen ID. Buzz">
    </a>
  </p>

[![Latest release](https://img.shields.io/github/v/release/dannymcc/may)](https://github.com/dannymcc/may/releases/latest)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Docker](https://img.shields.io/badge/Docker-Compose-2496ED)](#quick-start)
[![PWA](https://img.shields.io/badge/PWA-ready-5A0FC8)](#your-first-vehicle)

**[Get started](#quick-start) · [mTLS security](#optional-mtls-security) · [Bring your records](#bring-your-records) · [Screenshots](#screenshots) · [User guide](docs/guide.md)**

</div>

## What can I do with May?

| Task | How May helps |
| --- | --- |
| 🚗 **Manage a garage** | Keep one car’s history or share a whole garage with family or colleagues. Choose who can view or edit records. |
| ⚡ **Log fuel and charging** | Record a fill-up from your phone, compare fuel economy or track the cost of charging at home and on the road. |
| 🧾 **Track expenses** | Save receipts, schedule recurring payments and export a PDF with the paperwork attached. |
| 🔧 **Plan maintenance** | Schedule services by date, mileage or engine hours. Get reminders for MOTs, insurance and tax renewals. |
| 📊 **Understand costs** | Compare monthly spending and see what each vehicle costs per mile or kilometre. |
| 🏠 **Connect your tools** | Add reminders to your calendar, display vehicle data in Home Assistant or send alerts through ntfy. |
| 🔐 **Require trusted devices** | Optionally require a verified client certificate before anyone can reach May's login or API. |

## Quick start

For a new installation, run these commands on a machine with Docker Compose, curl and OpenSSL. They create a directory, download the Compose file and generate a unique key for May.

```bash
mkdir may && cd may &&
curl -fsSLO https://raw.githubusercontent.com/dannymcc/may/main/docker-compose.yml &&
key=$(openssl rand -hex 32) &&
printf 'SECRET_KEY=%s\n' "$key" > .env &&
docker compose up -d &&
docker compose logs may
```

1. Open [localhost:5050](http://localhost:5050) on the same machine, or use your server’s address on port `5050`.
2. Sign in as **admin** with the generated password in the logs. If May is still starting, run `docker compose logs may` again.
3. [Add your first vehicle](#your-first-vehicle) or [import your existing records](#bring-your-records).

The Compose setup saves your database and uploads in a Docker volume mounted at `/app/data`. Keep the `.env` file for future starts.

[Docker run and manual installation](docs/guide.md#installation) · [Configuration](docs/guide.md#configuration) · [Troubleshooting](docs/guide.md#troubleshooting)

## Optional mTLS security

Mutual TLS (mTLS) adds a device-certificate check before May's login page. Your browser or API client must present a certificate issued by your trusted client certificate authority (CA). May's normal login, API-key authentication and garage permissions still apply.

The optional [Caddy Compose stack](deploy/mtls/compose.yml) protects every HTTPS route, including the API, calendar feeds and health endpoint. It keeps May's backend port private and enables HTTPS-only session and remember-me cookies.

To enable it, follow the [mTLS setup guide](docs/mtls.md):

1. Issue a certificate for each device and import it into the browser or client.
2. Configure your domain and secret key in the standalone stack, and provide the client CA's **public certificate**.
3. Start the stack and verify that connections without a trusted client certificate are rejected.

Use the mTLS stack as your installation's standalone Compose setup, with the backend port kept private so clients cannot bypass the certificate check. All clients, including Home Assistant and calendar subscribers, need client-certificate support. The guide covers certificate issuance, existing installations, verification and CA rotation.

## Your first vehicle

Add a vehicle, log your latest fill-up or charge, then set a reminder for your next service. For quick access at the pump, add May to your phone’s home screen from a supported browser.

Sharing a car? Open **Manage garages** on the dashboard, add another May user as an editor and assign the vehicle to the garage. [Learn how garage access works](docs/guide.md#garages-and-mileage-history).

## Bring your records

Open **Settings → Import / Export → Import Data** and choose your source.

| Coming from | What to upload |
| --- | --- |
| Fuelly | CSV export |
| Hammond | SQLite database (`.db`) |
| Clarkson | MySQL dump (`.sql`) |
| Another May installation | JSON for records only, or a full ZIP backup for records, photos and attachments |

When restoring a May backup, you can review what will be added before confirming. [Read the restore guide](docs/guide.md#import-and-restore).

## Screenshots

Select an image to see it at full size.

| Dashboard | Vehicle costs and quick actions |
| --- | --- |
| [![May dashboard showing monthly spending, cost per mile and nearby fuel prices](screenshots/dashboard.png)](screenshots/dashboard.png) | [![Vehicle details with fuel, trip and expense buttons](screenshots/vehicle_details.png)](screenshots/vehicle_details.png) |

<details>
<summary>See integrations and import options</summary>

![Calendar, Home Assistant and other integrations](screenshots/integrations.png)

![Import options for existing vehicle records](screenshots/import_export.png)

</details>

## Documentation and support

- [User guide](docs/guide.md) · [User roles](docs/guide.md#user-roles) · [Supported languages](docs/guide.md#supported-languages)
- [Home Assistant](docs/guide.md#home-assistant) · [Calendar subscriptions](docs/guide.md#calendar-subscription) · [REST API](docs/guide.md#api)
- [mTLS setup and device certificates](docs/mtls.md)
- [Release notes](CHANGELOG.md) · [Report a bug or request a feature](https://github.com/dannymcc/may/issues) · [Security policy](SECURITY.md)

Contributions are welcome. Follow the [development setup](docs/guide.md#development-setup), including `pybabel compile -d app/translations` to build the translations.

## About May

Named after James May, completing the Top Gear trio alongside [Clarkson](https://github.com/linuxserver/Clarkson) and [Hammond](https://github.com/AlfHou/hammond).

Created by [Danny McClelland](https://github.com/dannymcc). App icon by [@lancetm714](https://github.com/lancetm714). Released under the [MIT License](LICENSE).

[Buy me a coffee](https://buymeacoffee.com/d3hkz6gwle)
