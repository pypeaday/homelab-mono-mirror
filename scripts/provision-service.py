#!/usr/bin/env python3
"""Provision the mechanical 80% of a new homelab service — idempotent.

Does: compose scaffold, zfs dataset, sanoid registration, vault replication
inclusion and services.csv row.
Does NOT: choose SSO mode, write the app's image/secrets, probes, tiles.
Those are decision points — see docs/golden-path.md.

Usage: scripts/provision-service.py <name> [--port N] [--internal-port M]
"""
import argparse
import os
import subprocess
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def sh(cmd, check=True, capture=True, host=None):
    if host:
        cmd = ["ssh", host, cmd]
    r = subprocess.run(cmd, shell=isinstance(cmd, str), capture_output=capture, text=True)
    if check and r.returncode != 0:
        print(f"FAILED: {cmd}\n{r.stderr.strip()[:300]}", file=sys.stderr)
        sys.exit(1)
    return r

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("name")
    ap.add_argument("--port", default="")
    ap.add_argument("--internal-port", default="")
    args = ap.parse_args()
    name = args.name
    if not name.replace("-", "").isalnum():
        sys.exit("name must be alphanumeric-plus-dashes")

    domain = f"{name}.paynepride.com"
    dataset = f"tank/encrypted/docker/{name}-zfs"
    datadir = f"/{dataset}"
    compose_dir = os.path.join(REPO_ROOT, "compose", "ghost", name)
    internal = args.internal_port or args.port or "TODO"

    print(f"== provisioning {name} ==")

    # 1. compose scaffold
    if os.path.isdir(compose_dir):
        print(f"1. compose dir exists — skipping scaffold")
    else:
        os.makedirs(compose_dir)
        ports = f'    ports:\n      - "{args.port}:{args.internal_port or args.port}"\n' if args.port else ""
        compose = f'''services:
  {name}:
    image: "TODO:image:tag"
    container_name: "{name}"
{ports}    volumes:
      - {datadir}/data:/data
    environment:
      TZ: "America/Chicago"
    env_file: .env
    restart: unless-stopped
    mem_limit: 512m
    memswap_limit: 512m
    networks:
      - phantomlink
    labels:
      traefik.enable: "true"
      traefik.http.routers.{name}.entrypoints: "websecure"
      traefik.http.routers.{name}.rule: "Host(`{domain}`)"
      traefik.http.routers.{name}.tls.certresolver: letsencrypt
      traefik.http.routers.{name}.tls.domains[0].main: "paynepride.com"
      traefik.http.routers.{name}.tls.domains[0].sans: "*.paynepride.com"
      traefik.http.services.{name}.loadbalancer.server.port: "{internal}"
      # SSO decision required — pick ONE (docs/golden-path.md step 8):
      # forward-auth: uncomment these two lines AND create proxy provider+app in authentik
      # traefik.http.routers.{name}.middlewares: "authentik-forward@file"
      # (outpost router pair — copy from compose/ghost/frigate/docker-compose.yml)
      # native OIDC: no middleware — configure provider in authentik + app
      # deliberate public: document why in the service README

networks:
  phantomlink:
    external: true
'''
        open(os.path.join(compose_dir, "docker-compose.yml"), "w").write(compose)
        open(os.path.join(compose_dir, ".env.example"), "w").write("# copy to .env on ghost — never commit real values\n")
        print(f"1. scaffolded {compose_dir}")

    # 2. zfs dataset (create is zfs-allow-delegated; mount needs the one-time
    # sudoers rule /etc/sudoers.d/zfs-mount-nic — installed 2026-12-26).
    # zfs create can create the dataset but still exit nonzero when the
    # unprivileged auto-mount is denied; verify+converge the mounted state
    # separately instead of chaining it to create.
    r = sh(f"zfs list -o name {dataset} 2>/dev/null", check=False, host="ghost")
    if r.returncode == 0 and dataset in r.stdout:
        print("2. dataset exists — skipping create")
    else:
        cr = sh(f"zfs create {dataset}", check=False, host="ghost")
        if cr.returncode != 0:
            check = sh(f"zfs list -o name {dataset} 2>/dev/null", check=False, host="ghost")
            if not (check.returncode == 0 and dataset in check.stdout):
                print(f"FAILED: zfs create {dataset}\n{cr.stderr.strip()[:300]}", file=sys.stderr)
                sys.exit(1)
            print("2. dataset created but auto-mount was denied — mounting explicitly")
        else:
            print(f"2. created {dataset}")
    mounted = sh(f"zfs list -H -o mounted {dataset}", host="ghost").stdout.strip()
    if mounted != "yes":
        sh(f"sudo -n zfs mount {dataset}", host="ghost")
        print("2. dataset mounted")
    sh(f"chmod 2775 {datadir}", host="ghost")

    # 3. sanoid registration (user-owned symlink target; timer re-reads config)
    sanoid_conf = "/home/nic/zfs-ops/hosts/ghost/sanoid.conf"
    r = sh(f"grep -c '^\\[{dataset}\\]' {sanoid_conf}", check=False, host="ghost")
    if r.stdout.strip() != "0" and r.returncode == 0:
        print("3. sanoid block exists — skipping")
    else:
        block = f"\n[{dataset}]\n  use_template = docker\n  recursive = no\n"
        sh(f"printf '%s' '{block}' >> {sanoid_conf}", host="ghost")
        sh("cd /home/nic/zfs-ops && git add hosts/ghost/sanoid.conf && git commit -q -m 'sanoid: register " + dataset + "' && git push -q", check=False, host="ghost")
        print("3. sanoid block registered (active within a minute via sanoid.timer)")

    # 4. vault replication inclusion
    sync_script = "/home/nic/zfs-ops/hosts/ghost-vault/syncoid-replication.sh"
    line = f"syncoid --no-sync-snap --sendoptions=w --no-privilege-elevation nic@ghost:{dataset} {dataset}"
    r = sh(f"grep -c '{dataset}' {sync_script}", check=False, host="ghost")
    if r.stdout.strip() != "0":
        print("4. vault replication entry exists — skipping")
    else:
        ins = line.replace("'", "'\\''")
        sh(f"printf '%s\\n' '{ins}' >> {sync_script} && cd /home/nic/zfs-ops && git add hosts/ghost-vault/syncoid-replication.sh && git commit -q -m 'replication: include {dataset}' && git push -q", host="ghost")
        sh("cd /home/nic/zfs-ops && git pull -q", check=False, host="ghost-vault")
        print("4. vault replication entry added + pulled on ghost-vault")

    # 5. services.csv row
    csv_path = os.path.join(REPO_ROOT, "compose", "services.csv")
    rows = open(csv_path).read() if os.path.exists(csv_path) else ""
    if any(l.startswith(f"{name},ghost,") for l in rows.splitlines()):
        print("5. services.csv row exists — skipping")
    else:
        with open(csv_path, "a") as f:
            f.write(f"{name},ghost,{args.port},{internal},{domain},http://ghost:{args.port},yes,no,TODO,\n")
        print("5. services.csv row added")

    print(f"""
== mechanical provisioning complete for {name} ==
remaining DECISION steps (agent/human):
  a. fill in image + create host-local env: scripts/compose-env.py set {name} --stdin
  b. SSO mode: forward-auth / native OIDC / deliberate-public — see compose comments
  c. commit + push the compose change, then deploy:
     ssh ghost 'cd /home/nic/homelab-mono && git pull && cd compose/ghost/{name} && docker compose up -d'
  d. verify walled or deliberately open: curl -sk -o /dev/null -w '%{{http_code}}' https://{domain}
  e. uptime probe + homepage tile if wanted (manual dual-writes — see golden-path.md)
""")

if __name__ == "__main__":
    main()
