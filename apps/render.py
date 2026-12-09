import argparse
import ipaddress
import json
import re
import shlex
from pathlib import Path


APP_DIR = Path(__file__).resolve().parent
OWNER = "alasdair-cooper"
NETWORK = ipaddress.ip_network("10.89.81.0/24")
NAME = r"[a-z0-9][a-z0-9-]*"
PATH = r"/(?:[a-zA-Z0-9_-]+/)*"
COMPOSE_FILENAME = r"[a-zA-Z0-9][a-zA-Z0-9_.-]*\.ya?ml"


def require(condition, app, message):
    if not condition:
        raise ValueError(f"{app}: {message}")


def load_catalog():
    catalog = json.loads((APP_DIR / "catalog.json").read_text())
    unique = {key: set() for key in ("address", "path", "repository", "vps_dir")}
    for name, app in catalog.items():
        require(re.fullmatch(NAME, name), name, "invalid app name")
        app.setdefault("repository", f"{OWNER}/{name}")
        app.setdefault("image", f"ghcr.io/{OWNER}/{name}")
        app.setdefault("port", 80)
        app.setdefault("service", name)
        app.setdefault("health_path", app["path"])
        app.setdefault("vps_dir", f"{OWNER}/{name}")
        app.setdefault("vps_compose", "compose.personal-infra.yml")
        app.setdefault("image_variable", "DEPLOY_IMAGE")
        app.setdefault("image_state", ".personal-infra-image")
        require(re.fullmatch(PATH, app["path"]) and not app["path"].startswith("/_deploy/"),
                name, "route must have leading and trailing slashes and not use /_deploy/")
        require(re.fullmatch(PATH + r"[a-zA-Z0-9_-]*", app["health_path"]),
                name, "invalid health path")
        address = ipaddress.ip_address(app["address"])
        require(address in NETWORK and address not in
                (NETWORK.network_address, NETWORK.broadcast_address, NETWORK.network_address + 1),
                name, "address must be an available app-network address")
        require(type(app["port"]) is int and 1 <= app["port"] <= 65535, name, "invalid port")
        require(re.fullmatch(NAME, app["service"]), name, "invalid Compose service name")
        require(re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", app["repository"]),
                name, "invalid GitHub repository name")
        require(re.fullmatch(r"ghcr\.io/(?:[a-z0-9][a-z0-9_.-]*/)+[a-z0-9][a-z0-9_.-]*", app["image"]),
                name, "expected a GHCR image without a tag")
        require(re.fullmatch(rf"{OWNER}/(?:{NAME}/)*{NAME}", app["vps_dir"]),
                name, "invalid VPS deployment directory")
        require(re.fullmatch(COMPOSE_FILENAME, app["vps_compose"]),
                name, "invalid VPS Compose filename")
        require(re.fullmatch(r"[A-Z_][A-Z0-9_]*", app["image_variable"]),
                name, "invalid image environment variable")
        if "compose" in app:
            require(re.fullmatch(COMPOSE_FILENAME, app["compose"]) and
                    (APP_DIR / app["compose"]).is_file(), name, "missing custom Compose file")
        for key, values in unique.items():
            require(app[key] not in values, name, f"duplicate {key}: {app[key]}")
            values.add(app[key])
    return catalog


def nginx_config(catalog, template):
    marker = "    # APP_ROUTES"
    if template.count(marker) != 1:
        raise ValueError("Nginx template must contain one APP_ROUTES marker")
    locations = []
    for app in sorted(catalog.values(), key=lambda app: (app["path"] == "/", app["path"])):
        path = app["path"]
        if path != "/" and app.get("redirect_slashless"):
            locations.append(
                f"    location = {path[:-1]} {{\n"
                "        absolute_redirect off;\n"
                f"        return 308 {path}$is_args$args;\n"
                "    }"
            )
        suffix = f":{app['port']}" if app["port"] != 80 else ""
        locations.append(
            f"    location {path} {{\n"
            f"        proxy_pass http://{app['address']}{suffix}/;\n"
            "    }"
        )
    return template.replace(marker, "\n\n".join(locations))


def compose_config(app):
    if "compose" in app:
        return (APP_DIR / app["compose"]).read_text()
    return f"""services:
  {app['service']}:
    image: "${{{app['image_variable']}}}"
    restart: always
    networks:
      applications:
        ipv4_address: {app['address']}
networks:
  applications:
    external: true
    name: personal-infra-apps
"""


def render_deploy(name, app, output):
    output.mkdir(parents=True, exist_ok=True)
    (output / "compose.yml").write_text(compose_config(app))
    settings = {
        "project": name,
        "image": app["image"],
        "container": f"{name}_{app['service']}_1",
        "health_url": f"http://127.0.0.1{app['health_path']}",
        "compose_file": app["vps_compose"],
        "image_variable": app["image_variable"],
        "image_state": app["image_state"],
        "image_prefix": f"{app['image_variable']}=" if app["image_state"] == ".env" else "",
        "network_address": app["address"] if app.get("attach_network") else "",
        "runtime_env": app.get("runtime_env", ""),
        "runtime_key": app.get("runtime_key", ""),
    }
    (output / "settings.sh").write_text("".join(
        f"{key}={shlex.quote(value)}\n" for key, value in settings.items()
    ))
    print(f"IMAGE_REPOSITORY={app['image'].removeprefix('ghcr.io/')}")
    print(f"VPS_APP_DIR={app['vps_dir']}")
    print(f"VPS_COMPOSE_FILE={app['vps_compose']}")


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    nginx = commands.add_parser("nginx")
    nginx.add_argument("template", type=Path)
    deploy = commands.add_parser("deploy")
    deploy.add_argument("app")
    deploy.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        catalog = load_catalog()
        if args.command == "nginx":
            print(nginx_config(catalog, args.template.read_text()), end="")
        else:
            render_deploy(args.app, catalog[args.app], args.output)
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(1, f"Cannot render app catalog: {error}\n")


if __name__ == "__main__":
    main()
