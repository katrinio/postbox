# Postbox Production Deployment

This guide covers deploying Postbox to a VPS using Docker Compose and nginx reverse proxy.

## Architecture

```
                    ┌─ postbox.finpipe.net (HTTPS)
                    │  nginx reverse proxy
                    │
                    │  location / → 127.0.0.1:8014
                    │
              ┌─────┴──────────────────────┐
              │  FastAPI + Jinja2           │
              │  0.0.0.0:8000 (→ host 8014)│
              │                            │
              │  ├── /login                │
              │  ├── /auth/google          │
              │  ├── /auth/telegram        │
              │  ├── /logout               │
              │  ├── / (journal)           │
              │  ├── /static/...           │
              │  ├── /api/health           │
              │  ├── /api/ready            │
              └────────────────────────────┘

        Docker container (postbox)

        Published ports (from host):
        - 127.0.0.1:8014  → FastAPI (proxied via nginx)

        Persistence:
        - ./data/postbox.db mounted as /data (SQLite)
        - Logs rotated via docker json-file driver
```

## Prerequisites

- Ubuntu/Debian server with Docker and Docker Compose
- nginx reverse proxy (configured outside this repository)
- curl or equivalent for health checks
- Infisical CLI configured for Machine Identity Universal Auth
- Google OAuth and Telegram Login credentials

## Initial Setup

### 1. Create Application Directory

```bash
sudo mkdir -p ~/projects/postbox
sudo chown $USER:$USER ~/projects/postbox
cd ~/projects/postbox
```

### 2. Clone Repository

```bash
git clone https://github.com/katrinio/postbox.git .
```

### 3. Configure Environment

Create `.env` with non-secret production configuration:

```bash
cat > .env << 'EOF'
# Session security
POSTBOX_COOKIE_SECURE=true
POSTBOX_DEV_LOGIN=false

# Configuration
POSTBOX_DATABASE_URL=sqlite+aiosqlite:////data/postbox.db
POSTBOX_REGISTRATION_LIMIT=5
POSTBOX_REGISTRATION_MODE=invite
POSTBOX_DAILY_REGISTRATION_LIMIT=3
LOG_LEVEL=INFO

# Uvicorn
POSTBOX_API_HOST=127.0.0.1
POSTBOX_API_PORT=8000
POSTBOX_API_RELOAD=false
EOF

chmod 600 .env
```

Store `POSTBOX_JWT_SECRET_KEY`, both providers' client secrets and IDs, and the
registered callback URLs in Infisical environment `prod`, path `/postbox`.
Store the Machine Identity
bootstrap configuration outside the repository:

```bash
mkdir -p ~/.config/infisical
chmod 700 ~/.config/infisical

# ~/.config/infisical/postbox-auth.env
INFISICAL_CLIENT_ID=...
INFISICAL_CLIENT_SECRET=...
INFISICAL_PROJECT_ID=...

chmod 600 ~/.config/infisical/postbox-auth.env
```

#### Registration

The default `invite` mode requires an invitation for a new journal through either provider.
Generate one code on the VPS from the Postbox directory after applying migrations.

```bash
docker compose exec -T postbox /opt/venv/bin/python -m postbox.auth.invitations
```

Send the code privately. It expires after 24 hours and is redeemed once. On /login,
choose **Создать журнал по приглашению**, enter the code, then sign in within 10 minutes.
`closed` blocks new journals. `open` allows up to `POSTBOX_DAILY_REGISTRATION_LIMIT` new
journals per UTC day. All modes enforce the total limit and allow existing approved users.
A user over a limit is kept as pending and gets in once approved from cockpit.
A disabled user is signed out on the next request and cannot sign in again.
For local development with a new database, set `POSTBOX_REGISTRATION_MODE=open` explicitly.

#### Contact addresses

A contact can keep a postal address. It is encrypted with AES-GCM before it reaches the
database, so the database file and its backups hold only ciphertext. Set
`POSTBOX_ADDRESS_KEY` in Infisical `prod /postbox` to a new key:

```bash
python -c "import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

Keep a copy of the key outside the server, for example in a password manager. Without
the key the stored addresses cannot be read. Do not change the key: there is no
re-encryption yet. Without the variable the address field is hidden. An invalid key
stops the app at start.

#### Cockpit admin API

Cockpit, the private admin app, manages registration through `/admin-api/`. Set
`POSTBOX_ADMIN_TOKEN` in Infisical `prod /postbox` to the value of `COCKPIT_TOKEN_POSTBOX`
in `prod /cockpit`; without it the API answers 404. Cockpit calls `http://postbox:8000`
over the external Docker network `hub` (create it once with `docker network create hub`)
with `Authorization: Bearer <token>` and `Host: postbox.finpipe.net`.

| Method | Effect |
|---|---|
| `GET /admin-api/settings` | `{registration}` |
| `PUT /admin-api/settings` | set the mode; it then overrides `POSTBOX_REGISTRATION_MODE` |
| `POST /admin-api/invitations` | `{url, expires_at}`: a link `/invite/<code>` that keeps the code for the next sign-in |
| `GET /admin-api/users` | `[{id, name, username, telegram_id, email, created_at, approved_at, disabled_at}]`; `email` is the verified Google address, saved at Google sign-in |
| `POST /admin-api/users/{id}/approve`, `/disable`, `/enable` | manage access |

nginx must keep the API off the internet: add `location /admin-api/ { return 404; }`
to the server block.

#### Optional Google sign-in

Create a Web application OAuth client in [Google Auth Platform](https://console.cloud.google.com/auth/clients).
Register the exact HTTPS callback URL under Authorized redirect URIs. Set the following keys
in Infisical under `prod /postbox` and redeploy.

```dotenv
POSTBOX_GOOGLE_CLIENT_ID=your-client-id.apps.googleusercontent.com
POSTBOX_GOOGLE_CLIENT_SECRET=your-client-secret
POSTBOX_GOOGLE_REDIRECT_URI=https://postbox.finpipe.net/auth/google/callback
```

For local testing, register the loopback callback from `.env.example` with a separate client.
Use the same host in the browser and the callback. If the consent screen is in testing mode,
add the Google account as a test user. The login button appears when all three values are set.

Existing Telegram users can sign in directly with Telegram and then choose
**Привязать Google** in the header to attach Google to the same journal.
Signing in with an unlinked Google account creates a separate journal, subject to
the registration limit. Accounts are never matched by name or email.

#### Telegram sign-in

Create or select the Hub Bot's Login Widget client in BotFather, then allow
`https://postbox.finpipe.net` and the exact callback URL below. Add these values
to `prod /postbox` in Infisical and redeploy:

```dotenv
POSTBOX_TELEGRAM_CLIENT_ID=your-client-id
POSTBOX_TELEGRAM_CLIENT_SECRET=your-client-secret
POSTBOX_TELEGRAM_REDIRECT_URI=https://postbox.finpipe.net/auth/telegram/callback
```

The deployment passes these three values into the Postbox container. Hub Bot's
menu remains a regular link to the Postbox login page.

### 4. Create Data Directories

```bash
mkdir -p data backups
```

The `data/` directory will be mounted inside the container as `/data` and persist across restarts.

### 5. Build Docker Image

```bash
docker compose build
```

Or pull pre-built image:

```bash
docker compose pull
```

### 6. Start Application

```bash
docker compose up -d
```

Verify containers are running:

```bash
docker compose ps
```

Check readiness:

```bash
curl -s http://127.0.0.1:8000/api/ready | jq .
```

## nginx Configuration

Configure nginx to reverse proxy all traffic to the FastAPI application.

After Phase 3, the Python app serves both HTML pages and JSON API endpoints.
There is no longer a separate frontend upstream.

Example `/etc/nginx/sites-available/postbox.finpipe.net`:

```nginx
# These directives belong in the http context, outside the server blocks.
# An empty limit key excludes ordinary journal requests and static assets.
map $uri $postbox_auth_ip {
    default "";
    ~^/(auth/|login$) $binary_remote_addr;
}
map $uri $postbox_auth_service {
    default "";
    ~^/(auth/|login$) postbox;
}
limit_req_zone $postbox_auth_ip zone=postbox_auth_ip:1m rate=12r/m;
limit_req_zone $postbox_auth_service zone=postbox_auth_total:1m rate=5r/s;

# Invitation and OAuth codes are in the address, and the address is also in the Referer: log neither.
log_format no_url '$remote_addr [$time_local] $server_name $request_method $status $body_bytes_sent $request_time';

upstream postbox {
    server 127.0.0.1:8014;
}

server {
    listen 80;
    listen [::]:80;
    server_name postbox.finpipe.net;

    # Also here: the redirect sees the same addresses.
    access_log /var/log/nginx/access.log no_url;
    error_log /var/log/nginx/error.log crit;

    # Redirect HTTP to HTTPS
    return 301 https://$server_name$request_uri;
}

server {
    listen 443 ssl http2;
    listen [::]:443 ssl http2;
    server_name postbox.finpipe.net;

    access_log /var/log/nginx/access.log no_url;
    error_log /var/log/nginx/error.log crit;

    # SSL configuration
    ssl_certificate     /etc/letsencrypt/live/postbox.finpipe.net/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/postbox.finpipe.net/privkey.pem;

    # Security headers
    add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
    add_header X-Content-Type-Options "nosniff" always;
    add_header X-Frame-Options "SAMEORIGIN" always;
    add_header X-XSS-Protection "1; mode=block" always;
    add_header Referrer-Policy "strict-origin-when-cross-origin" always;

    # All traffic to the Python application
    location / {
        limit_req zone=postbox_auth_ip burst=6 nodelay;
        limit_req zone=postbox_auth_total burst=10 nodelay;
        limit_req_status 429;
        proxy_pass http://postbox;

        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        proxy_connect_timeout 60s;
        proxy_send_timeout 60s;
        proxy_read_timeout 60s;
    }

    # Health check endpoint (not proxied, kept internal)
    location = /_nginx_health {
        access_log off;
        return 200 "healthy\n";
        add_header Content-Type text/plain;
    }
}
```

The login limits apply to both Google and Hub. They assume nginx receives client traffic
directly. Behind another proxy, configure the real client IP using only trusted proxy
addresses before enabling the per-IP limit. The application also caps concurrent Google
exchanges at four per worker. These limits protect the application from request bursts.
For attacks saturating the VPS network link, use upstream DDoS protection.

### Limits of the nginx error log

`error_log` has no format: every line about a request holds its address and `Referer`. `crit` leaves out the
frequent ones, such as an unreachable application or a body that is too large, but **it does not remove the
risk**: a rare `crit` error, for example a temporary file that cannot be written, still records the address with
its code. Invitations expire after 24 hours and work once, and OAuth codes are used at once, so keep the rotation
short and the file readable by administrators only.

The price of `crit`: nginx no longer says why a request failed. Look at the status in the access log (502 and 504
mean that the application did not answer) and at the logs of the container.

### Enable and Test

```bash
# Enable site
sudo ln -s /etc/nginx/sites-available/postbox.finpipe.net \
  /etc/nginx/sites-enabled/postbox.finpipe.net

# Test nginx configuration
sudo nginx -t

# Reload nginx
sudo systemctl reload nginx

# Verify proxy is working
curl -s https://postbox.finpipe.net/api/ready | jq .
```

### SSL Certificate

Use Certbot for Let's Encrypt:

```bash
sudo certbot certonly --webroot -w /var/www/html \
  -d postbox.finpipe.net
```

Or use your existing certificate management.

## Database Management

### Backup

Manually create a backup:

```bash
./scripts/backup_sqlite.sh
```

This creates timestamped backups in `./backups/` using SQLite's atomic `VACUUM INTO` command.

For automated backups, add a cron job:

```bash
# Run backup daily at 05:30 UTC
30 5 * * * cd ~/projects/postbox && \
  SOURCE_DB=data/postbox.db BACKUP_DIR=backups ./scripts/backup_sqlite.sh

# Cleanup old backups (older than 30 days) every week
0 2 * * 0 cd ~/projects/postbox && \
  BACKUP_DIR=backups RETENTION_DAYS=30 find backups -name "postbox-*.db" \
  -mtime +30 -delete
```

### Restore from Backup

To restore from a backup:

1. Stop the application:

   ```bash
   docker compose stop
   ```

2. Restore the database:

   ```bash
   cp data/postbox.db data/postbox.db.broken
   cp backups/postbox-TIMESTAMP.db data/postbox.db
   ```

3. Verify integrity:

   ```bash
   ./scripts/verify_backup.sh backups/postbox-TIMESTAMP.db
   ```

4. Restart:

   ```bash
   docker compose up -d
   ```

5. Confirm health:

   ```bash
   curl -s https://postbox.finpipe.net/api/ready | jq .
   ```

## Monitoring

### Uptime Kuma

Configure Uptime Kuma to monitor readiness:

- **Type**: HTTP(s)
- **URL**: `https://postbox.finpipe.net/api/ready`
- **Method**: GET
- **Accepted Status Code**: 200
- **Interval**: 60 seconds
- **Retries**: 2
- **Timeout**: 10 seconds

Expected response:

```json
{
  "status": "ok"
}
```

### Container Logs

View recent logs:

```bash
docker compose logs --tail=100 postbox
```

Follow logs in real-time:

```bash
docker compose logs -f postbox
```

Every record is one line of JSON, in the [format of Hub Kit](https://github.com/katrinio/hub-kit/blob/main/docs/logging.md).
Find errors, server errors and everything about one request (its ID is in the `X-Request-ID` header of the answer):

```bash
docker compose logs --no-log-prefix postbox | grep '"level": "ERROR"'
docker compose logs --no-log-prefix postbox | grep '"status": 5'
docker compose logs --no-log-prefix postbox | grep '"request_id": "<ID>"'
```

Requests are logged with the template of their route, such as `/invite/{code}`, never with the address. Texts of
exceptions are hidden, because they may quote data of users; the class and the stack trace stay. `LOG_LEVEL` sets
the level. Recreating the container deletes its log.

### Service Status

```bash
docker compose ps
docker stats
```

## Deployment

### Automatic Deployment (GitHub Actions)

A push to `main` runs the tests, then the release. A new release (`feat`, `fix` or `chore(deps)`) is deployed. To roll back or to deploy without a release, run **🚀 Deploy** by hand with a tag or a commit SHA. To enable this, configure these GitHub repository secrets:

- **VPS_HOST** — Hostname or IP address of your VPS
- **VPS_USER** — SSH username (e.g., `ubuntu`, `root`)
- **VPS_SSH_KEY** — Private SSH key for authentication
- **VPS_PORT** — (Optional) SSH port, defaults to 22

The workflow automatically:
1. SSHes into the VPS and checks out the release tag
2. Authenticates the Machine Identity with Infisical
3. Validates configuration with secrets injected from `prod` `/postbox`
4. Rebuilds the image and applies migrations on the VPS
5. Recreates the service with runtime secrets injected by Infisical
6. Verifies the readiness check

If the check fails, the workflow prints only the state of the container and counts of its warnings and errors
(`scripts/deploy_summary.py`), because anyone can read the workflow log of a public repository. The log itself
stays on the server: `docker compose logs postbox`.

### Manual Deployment

Deploy the latest code manually:

```bash
cd ~/projects/postbox
./scripts/deploy.sh
```

This script:
1. Fetches latest code
2. Creates database backup
3. Rebuilds Docker image
4. Restarts containers (gracefully, no data loss)
5. Waits for health check
6. Shows status

### Rollback

If deployment fails or issues are found, rollback to previous commit:

```bash
git log --oneline | head -5
git reset --hard <commit-hash>
./scripts/deploy.sh
```

## Login Configuration

### Production checklist

Authentication is handled directly by Google and Telegram:
- Google OAuth callback is registered as `https://postbox.finpipe.net/auth/google/callback`
- Telegram Login callback is allowlisted in BotFather as `https://postbox.finpipe.net/auth/telegram/callback`
- Provider client IDs and secrets are available to the Postbox service through Infisical
- `POSTBOX_JWT_SECRET_KEY` is strong (32+ chars)
- `POSTBOX_COOKIE_SECURE=true` (cookies require HTTPS)
- `POSTBOX_DEV_LOGIN=false` (no dev bypass in production)

## Troubleshooting

### Containers won't start

```bash
docker compose logs postbox
```

Check:
- Is `.env` file present and readable?
- Is `~/.config/infisical/postbox-auth.env` present and readable?
- Can the Machine Identity read `prod` `/postbox`?
- Is port 8014 available? (`lsof -i :8014`)
- Is `/data` directory writable?

### Health check failing

```bash
docker compose exec postbox curl http://127.0.0.1:8000/api/ready
```

Check:
- Is database file writable?
- Is `/data` directory mounted?
- Are database migrations applied?

### nginx 502 Bad Gateway

```bash
# Test FastAPI directly (bypassing nginx)
curl -v http://127.0.0.1:8014/api/ready

```

Check:
- Are containers running? `docker compose ps`
- Is port 8014 listening? `netstat -an | grep 8014`
- Check container logs: `docker compose logs --tail=50 postbox`

### Database locked

SQLite can lock if two processes access it simultaneously. If you see `database is locked`:

1. Stop the application: `docker compose stop`
2. Verify integrity: `sqlite3 data/postbox.db "PRAGMA integrity_check;"`
3. Restart: `docker compose up -d`

## Maintenance

### Update Application Code

```bash
cd ~/projects/postbox
git fetch origin main
git reset --hard origin/main
docker compose build
docker compose up -d
```

Or use the deployment script:

```bash
./scripts/deploy.sh
```

### Update Docker Image

```bash
docker compose pull
docker compose up -d
```

### View Statistics

```bash
docker stats
docker system df
```

### Clean Up

Remove unused images and volumes:

```bash
docker image prune -f
docker system prune
```

**Warning**: Do not use `docker volume prune`; it may delete persistent data.

## File Permissions

The application runs as user `postbox` (UID 10001) inside the container.

The host directories must be readable/writable:

```bash
ls -la ~/projects/postbox/
drwxr-xr-x  data
drwxr-xr-x  backups
-rw-------  .env
```

If permission issues occur:

```bash
sudo chown -R $USER:$USER ~/projects/postbox/data
sudo chown -R $USER:$USER ~/projects/postbox/backups
```

---

**Questions?** Check the main [README.md](../README.md) or open an issue.
