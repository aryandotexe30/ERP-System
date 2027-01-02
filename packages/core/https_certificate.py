"""A certificate for an office network, where no public authority can vouch for a computer.

The first start makes a small authority of this installation's own. It can only vouch for private addresses and .local names,
so a device that trusts it is not open to anything else. The certificate that the server shows is signed by it, and is made
again when it runs out or the computer's addresses change. Devices don't notice, because what they trust stays the same.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import ipaddress
import json
import os
import re
import socket
import ssl
import subprocess
from dataclasses import dataclass
from typing import List

DAYS = 397  # the longest that phones accept without complaint
AUTHORITY_DAYS = 3650
PRIVATE = [ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8")]


@dataclass
class Certificate:
    cert: str
    key: str
    ca: str
    names: List[str]


def _own_names() -> List[str]:
    """The names and addresses that devices on the same network can use for this computer."""
    short = re.sub(r"[^a-z0-9-]", "", socket.gethostname().split(".")[0].lower())
    names = [f"{short}.local"] if short else []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("10.255.255.255", 1))  # sends nothing: it only asks which address would be used
            address = probe.getsockname()[0]
            if _is_private(address):
                names.append(address)
        except OSError:
            pass
    return names


def _is_address(name: str) -> bool:
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def _is_private(address: str) -> bool:
    return any(ipaddress.ip_address(address) in net for net in PRIVATE)


def _openssl(*args: str) -> None:
    try:
        subprocess.run(["openssl", *args], check=True, capture_output=True, text=True)
    except FileNotFoundError:
        raise RuntimeError("OpenSSL is needed to make a certificate. Install it, or give your own with --cert and --key") from None
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f"The certificate could not be made: {exc.stderr.strip()[-300:]}") from None


def fingerprint(cert_file: str) -> str:
    with open(cert_file, encoding="ascii") as fh:
        digest = hashlib.sha256(ssl.PEM_cert_to_DER_cert(fh.read())).hexdigest().upper()
    return ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))


def ensure_certificate(folder: str, extra_names: List[str]) -> Certificate:
    """The certificate to serve, made now if there is none yet or the one there no longer fits."""
    names = list(dict.fromkeys([*_own_names(), *(n.strip().lower() for n in extra_names if n.strip()), "localhost", "127.0.0.1"]))
    for name in names:
        private = _is_private(name) if _is_address(name) else name == "localhost" or re.fullmatch(r"[a-z0-9.-]+\.local", name)
        if not private:
            raise RuntimeError(f"{name} is a public name. Get a certificate for it and use --cert and --key")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    os.chmod(folder, 0o700)

    def path(name: str) -> str:
        return os.path.join(folder, name)

    made = Certificate(path("server.crt"), path("server.key"), path("tarasai-certificate.crt"), names[:-2])
    today = dt.date.today()
    try:
        with open(path("made.json"), encoding="utf-8") as fh:
            old = json.load(fh)
    except (OSError, ValueError):
        old = {}
    if old.get("names") == names and old.get("until", "") > str(today + dt.timedelta(days=30)) and all(os.path.isfile(f) for f in (made.cert, made.key, made.ca)):
        return made

    addresses = [n for n in names if _is_address(n)]
    alt = "\n".join([*(f"DNS.{i} = {n}" for i, n in enumerate(n for n in names if n not in addresses)), *(f"IP.{i} = {a}" for i, a in enumerate(addresses))])
    limits = ",".join(["permitted;DNS:local", "permitted;DNS:localhost", *(f"permitted;IP:{net.with_netmask}" for net in PRIVATE)])
    with open(path("openssl.cnf"), "w", encoding="ascii") as fh:
        fh.write(
            f"[req]\nprompt = no\ndistinguished_name = name\n[name]\nCN = TarasAI on {names[0][:40]}\n"
            f"[authority]\nbasicConstraints = critical,CA:TRUE,pathlen:0\nkeyUsage = critical,keyCertSign\nsubjectKeyIdentifier = hash\nnameConstraints = critical,{limits}\n"
            f"[server]\nbasicConstraints = critical,CA:FALSE\nkeyUsage = critical,digitalSignature\nextendedKeyUsage = serverAuth\nsubjectKeyIdentifier = hash\nauthorityKeyIdentifier = keyid\nsubjectAltName = @alt\n"
            f"[alt]\n{alt}\n"
        )
    previous = os.umask(0o077)  # keys are for this user only
    try:
        if not (os.path.isfile(made.ca) and os.path.isfile(path("authority.key"))):
            _openssl("ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", path("authority.key"))
            _openssl("req", "-x509", "-new", "-sha256", "-key", path("authority.key"), "-days", str(AUTHORITY_DAYS), "-config", path("openssl.cnf"), "-extensions", "authority", "-out", made.ca)
        _openssl("ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", made.key)
        _openssl("req", "-new", "-sha256", "-key", made.key, "-config", path("openssl.cnf"), "-out", path("server.csr"))
        _openssl("x509", "-req", "-sha256", "-in", path("server.csr"), "-CA", made.ca, "-CAkey", path("authority.key"), "-set_serial", str(int.from_bytes(os.urandom(15), "big")), "-days", str(DAYS), "-extfile", path("openssl.cnf"), "-extensions", "server", "-out", made.cert)
    finally:
        os.umask(previous)
    with open(path("made.json"), "w", encoding="utf-8") as fh:
        json.dump({"names": names, "until": str(today + dt.timedelta(days=DAYS))}, fh)
    return made
