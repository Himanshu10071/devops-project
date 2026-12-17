# Guest demo deployment and testing

The guest demo is off by default. The EC2 setup below uses the existing Compose stack, PostgreSQL database, and host Nginx instance. It needs the site's HTTPS hostname and certificate.

## Configure EC2

1. Set the following values in the existing server-side Compose environment file. Keep the existing `POSTGRES_PASSWORD` and set `STAFF_PASSWORD` to the existing staff password. Use `openssl rand -hex 32` to generate a stable, private `DEMO_IP_SECRET`.

   ```dotenv
   DEMO_ORIGIN=https://ironpulse.example.org
   DEMO_IP_SECRET=<32-byte random value in hex>
   DEMO_TRUSTED_PROXIES='["172.18.0.1/32"]'
   STAFF_PASSWORD=<existing staff password>
   DEMO_ACTION_LIMIT=3
   DEMO_SESSION_TTL_SECONDS=3600
   ```

   Replace the example address with the exact IP from which the backend container receives connections from host Nginx. For a standard Linux Compose bridge this is normally the bridge gateway. Check it with `docker network inspect ironpulse_default --format '{{(index .IPAM.Config 0).Gateway}}'`. Use `/32` for an IPv4 peer or `/128` for IPv6. The loopback port bindings in the override keep the backend, frontend, and database out of public reach. Allow public inbound traffic on the host's HTTPS port, plus HTTP if using the redirect or ACME challenge. The application reads the socket peer directly, then accepts the single `X-IronPulse-Client-IP` value only from the configured proxy. The supplied Nginx location replaces it with `$remote_addr`. Keep this origin on a direct Internet-facing listener or explicitly configure Nginx real-IP trust before adding an upstream proxy.

2. On the existing Compose project, start the updated services with the override. Preserve the project name and volume. The backend entrypoint applies Alembic revision `0003_guest_demo` before serving.

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.ec2.yml up -d --build --wait
   ```

3. Merge [the Nginx settings](nginx/ironpulse.conf) into the existing virtual host. Update the hostname and certificate paths. Place `limit_req_zone` in the `http` context. Keep the existing TLS provisioning and any staff access restrictions. FastAPI requires the configured staff credential on the ordinary business and member APIs. The demo location strips any supplied Authorization header before forwarding.

   ```bash
   sudo nginx -t
   sudo systemctl reload nginx
   curl -fsS https://ironpulse.example.org/api/demo/session
   curl -s -o /dev/null -w '%{http_code}\n' https://ironpulse.example.org/api/members
   ```

   The first request should return an inactive session with the available action count. The second should return 401 without a staff login. In a fresh browser, open the HTTPS site, select **Try Demo**, and refresh after a successful action to check that the remaining count persists.

For local browser testing, use `http://localhost:3000`. Set `DEMO_ORIGIN` to the exact browser origin, including any non-default port and without a trailing slash. Use HTTPS on EC2. If running Uvicorn yourself for the demo, pass `--no-proxy-headers` so guest checks see the socket peer.

## Quotas and data retention

- Guests get a hard-expiring session cookie. Each session has its own sample member, and its writes can touch only rows owned by that session. The demo has a separate fictional catalog. Guest forms ask for a fictional name and do not accept contact details. Use sample values in names and search fields.
- The network can make three successful actions in a rolling hour by default. The same allowance applies across all of its guest sessions. Session starts allow five per ten minutes, and API requests allow 180 per minute. The Nginx example also limits incoming demo traffic. Guests can continue browsing after the action allowance is exhausted. Lower limits can be set for the action allowance and session lifetime.
- Quotas use a keyed digest of IPv4 addresses or IPv6 /64 prefixes. Shared networks share the allowance. Changing networks invalidates the session, and a different address can obtain a fresh allowance. Rotating the digest secret also invalidates active sessions and their quotas. Nginx can still log client addresses and request URLs according to its access log settings.
- The running backend cleans up expired sessions and inactive rate-limit entries about once a minute. Foreign keys delete the session's members and check-ins. To disable guest access while keeping cleanup running, set `DEMO_ENABLED=false` and keep `DEMO_IP_SECRET` configured until existing records expire.

## Run the local tests

Use a fresh, isolated Compose test project for each complete browser run. The fixture uses local test credentials, port 3000 on loopback, and an ephemeral loopback PostgreSQL port. These Bash commands start the stack and run the API, PostgreSQL concurrency, Compose, and browser tests.

```bash
docker compose -p ironpulse-guest-test -f docker-compose.yml -f docker-compose.demo-test.yml up -d --build --wait
python -m pip install -r backend/requirements-demo-tests.txt
python -m playwright install chromium
export DEMO_TEST_URL=http://localhost:3000
DB_ADDRESS=$(docker compose -p ironpulse-guest-test -f docker-compose.yml -f docker-compose.demo-test.yml port postgres 5432)
export DEMO_TEST_POSTGRES_URL="postgresql+psycopg://ironpulse:ironpulse@${DB_ADDRESS}/ironpulse"
(cd backend && python -m pytest -q)
(cd frontend && npm ci && npm run build)
```

Set `DEMO_TEST_BROWSER_CHANNEL=msedge` to use an installed Microsoft Edge instead of Playwright's Chromium. When finished, remove only the test project's resources and data.

```bash
docker compose -p ironpulse-guest-test -f docker-compose.yml -f docker-compose.demo-test.yml down --volumes
```
