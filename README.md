# mailcow-auto-discard

A companion container for [mailcow](https://mailcow.email) that stops your server from
repeatedly sending mail to external addresses that do not exist.

Some users keep mailing addresses that bounce with "user unknown" every time. Each attempt
tells the receiving servers that you send to invalid recipients, and your sending reputation
drops. mailcow-auto-discard watches postfix's log for those bounces. When one comes from a
sender you chose to watch, it adds the failed recipient to a postfix transport map that
discards further mail to that address. The mail never leaves your server again.

## How it works

1. It follows the `postfix-mailcow` container's log through the Docker API.
2. It remembers which queue IDs belong to mail from a watched sender (envelope sender or SASL
   login).
3. When a remote server bounces one of those messages because the recipient does not exist,
   it adds the recipient to `data/conf/postfix/extra_transport.map`.
4. It runs `postmap` and `postfix reload` inside the postfix container.
5. Entries expire after `EXPIRATION_DAYS`, so an address that is later created starts
   receiving mail again.

A bounce counts as "recipient does not exist" when:

- its status code is `5.1.1` or `5.1.10`, or
- the remote reply says so (`user unknown`, `no such user`, `does not exist`,
  `invalid mailbox`, `mailbox unavailable`, Microsoft 365's
  `Recipient address rejected: Access denied`). Replies with a `5.7.x` code (spam, policy,
  blocklists) or a code about the sender's own address (`5.1.7`, `5.1.8`) never count.

Safety rules:

- Recipients in any of your mailcow domains or alias domains (read from mailcow's database)
  are never listed.
- Only bounces from remote SMTP delivery count, never local delivery to Dovecot.
- Addresses in `EXCLUDED_RECIPIENTS` are never listed.

> [!NOTE]
> The transport map applies to everyone on the server. Once an address is listed, mail to it
> from **any** sender is discarded, not only mail from the watched senders.

## Requirements

- mailcow-dockerized (any recent version)
- Docker Compose v2

## Installation

All paths below are relative to your mailcow directory, usually `/opt/mailcow-dockerized`.

### 1. Create the transport map

Postfix defers all mail while a configured map file is missing, so create an empty one first:

```sh
touch data/conf/postfix/extra_transport.map
docker compose exec postfix-mailcow postmap /opt/postfix/conf/extra_transport.map
```

### 2. Tell postfix to use it

Get mailcow's current `transport_maps` value:

```sh
docker compose exec postfix-mailcow postconf -h transport_maps
```

In `data/conf/postfix/extra.cf` (create it if needed), set `transport_maps` to the new map
**followed by** that value, so the discard rules are checked first:

```
transport_maps = hash:/opt/postfix/conf/extra_transport.map, <value printed above>
```

Restart postfix and check the setting:

```sh
docker compose restart postfix-mailcow
docker compose exec postfix-mailcow postconf -h transport_maps
```

> [!IMPORTANT]
> This line replaces mailcow's own setting. After a mailcow update, repeat the `postconf`
> command above. If mailcow's default changed, update your line to match.

### 3. Add the container

Copy [`docker-compose.override.yml`](docker-compose.override.yml) into your mailcow directory.
If you already have an override file, merge the `mailcow-auto-discard` service into it. Then:

- set `WATCHED_SENDERS` to the domains and/or addresses to watch;
- pin `image:` to the release you want (see [Releases](#releases-and-versions));
- create the state directory: `mkdir -p /opt/mailcow-auto-discard/state`.

`DBNAME`, `DBUSER`, `DBPASS`, `TZ` and `COMPOSE_PROJECT_NAME` come from `mailcow.conf`
automatically.

```sh
docker compose up -d mailcow-auto-discard
docker compose logs -f mailcow-auto-discard
```

To try it out first without changing anything, add `DRY_RUN=true`. It then logs what it
would add and writes nothing.

## Configuration

All settings are environment variables. The provided
[`docker-compose.override.yml`](docker-compose.override.yml) lists every one of them with its
default value.

| Variable | Default | Description |
|---|---|---|
| `WATCHED_SENDERS` | *(required)* | Comma or space separated domains and/or addresses. A domain also covers its subdomains. Bounces only count for mail from these senders (envelope sender or SASL login). Formerly `WATCHED_SENDER_DOMAINS`, which still works. |
| `EXCLUDED_RECIPIENTS` | *(empty)* | Domains and/or addresses that are never listed. Listed entries that match are removed at startup. |
| `EXPIRATION_DAYS` | `30` | Days a recipient stays listed. `0` keeps entries forever. |
| `TRANSPORT_ACTION` | `discard:Auto-discarded due to permanent non-existent bounce` | Right-hand side of each map entry. With `error:5.1.1 Recipient does not exist (cached)`, senders get an immediate bounce from your own server instead of silence, so they can fix their address books. Your server still never contacts the remote one. |
| `SYNC_INTERVAL_SECONDS` | `60` | How often new entries are written to postfix, expired ones removed, and state saved. |
| `LOOKBACK_SECONDS` | `3600` | At startup, how much log history before the last processed position is re-read. Messages still in flight are then recognized. |
| `DRY_RUN` | `false` | Only log what would be added; write nothing. |
| `DBNAME`, `DBUSER`, `DBPASS` | from `mailcow.conf` | Used to read mailcow's domains. The password is passed to the MariaDB client through its environment, never its command line. |
| `COMPOSE_PROJECT_NAME` | from `mailcow.conf` | Used to find the postfix and MariaDB containers by their compose labels. |
| `POSTFIX_CONTAINER`, `MYSQL_CONTAINER` | *(auto)* | Container names, if auto-detection does not fit your setup. `DBHOST` still works for `MYSQL_CONTAINER`. |
| `MAP_FILE` | `/etc/postfix/extra_transport.map` | Map path inside this container. |
| `POSTFIX_MAP_FILE` | `/opt/postfix/conf/extra_transport.map` | The same file, as the postfix container sees it. |
| `STATE_FILE` | `/app/state/extra_transport_state.json` | Where listed recipients and the log position are kept. |
| `DOCKER_SOCKET` | `/var/run/docker.sock` | Docker socket path inside this container. |
| `HEARTBEAT_FILE` | `/tmp/mailcow-auto-discard.heartbeat` | File the health check reads. |
| `LOG_LEVEL` | `INFO` | `DEBUG` also logs ignored bounces to local recipients. |

## Operations

**See what is listed.** Each entry records when it was added, when it expires, which sender
triggered it and the remote server's reply:

```sh
jq .recipients /opt/mailcow-auto-discard/state/extra_transport_state.json
```

**Remove an address** (for example, it exists now): add it to `EXCLUDED_RECIPIENTS` and run
`docker compose up -d mailcow-auto-discard`. Editing the map by hand does not work: the
container rewrites the map from its state file.

**Restarts and mailcow updates** are handled. The container saves its position in the log
and resumes from there, so bounces logged while it was down are still picked up. When
postfix restarts, it reconnects on its own.

**Health check.** The image has a built-in Docker health check, shown by
`docker compose ps`. The container is healthy while it follows postfix's log and its last
transport map update succeeded. The check runs every 5 minutes, and every 30 seconds during
the first 5 minutes after start. It fails when the service has not confirmed it is working
for 3 × `SYNC_INTERVAL_SECONDS` (at least 2 minutes), for example because postfix is down
or `postmap` keeps failing. After two failed checks the container is marked `unhealthy`. To
see why, run:

```sh
docker compose exec mailcow-auto-discard python -m mailcow_auto_discard healthcheck
```

Docker does not restart unhealthy containers by itself. Use your monitoring, or a tool such
as autoheal, if you want that.

**State file.** If the state file cannot be read, the container stops with an error instead
of starting with an empty list, because an empty list would clear the transport map.

## Security

The container has access to the Docker socket, which is equivalent to root on the host. It
uses the socket to read postfix's log and to run `postmap`, `postfix reload` and one
read-only domain query inside mailcow's containers. It needs no network
(`network_mode: none`) and has no dependencies outside the Python standard library.

## Releases and versions

Versions follow [semantic versioning](https://semver.org) and always have three numbers
(`X.Y.Z`). Images are published to
`ghcr.io/agencianet-digital/mailcow-auto-discard` for `linux/amd64` and `linux/arm64`:

| Image tag | Built from |
|---|---|
| `X.Y.Z` | the release tag `vX.Y.Z` (or `X.Y.Z`) |
| `latest` | the newest release tag |
| `main` | the newest commit on `main` (unreleased) |

Pin a version (`:1.0.0`) in production.

To make a release, merge the pull requests to include, then tag `main` and push the tag:

```sh
git switch main && git pull
git tag v1.0.0
git push origin v1.0.0
```

Or create a release with a new `vX.Y.Z` tag on GitHub's Releases page. Either way, GitHub
Actions builds and publishes the image.

## Development

```sh
pip install pytest ruff
pytest
ruff check .
```

Changes go through pull requests: tests run and the image is built (not pushed) for every
pull request.

## Upgrading from the pre-1.0 script

- The state file is converted to the new format on first start; existing entries are kept.
- `CHECK_INTERVAL_SECONDS` is gone. The log is now followed continuously and changes are
  applied every `SYNC_INTERVAL_SECONDS`.
- The `/opt/mailcow-dockerized:/opt/mailcow-dockerized` volume is no longer needed.
- The container now uses a prebuilt image instead of `build:`.

## License

[MIT](LICENSE)
