import json
from datetime import UTC, datetime

import psutil
from flask import Flask, jsonify

app = Flask(__name__)

# Containerstatus und Füllstände schreibt der Host (scripts/update-status). Der
# Container selbst hat keinen Zugriff auf SD-Karte und Platte.
STATUS_FILE = "/runtime/status.json"


def get_temperature():
    try:
        with open(
            "/sys/class/thermal/thermal_zone0/temp"
        ) as file:
            return round(
                int(file.read().strip()) / 1000,
                1
            )
    except (FileNotFoundError, ValueError):
        return None


def get_host_status():
    try:
        with open(STATUS_FILE) as file:
            return json.load(file)

    except (OSError, json.JSONDecodeError):
        return {}


@app.get("/api/status")
def status():

    memory = psutil.virtual_memory()
    host = get_host_status()
    disk = host.get("disk", {})

    return jsonify({
        "timestamp": datetime.now(
            UTC
        ).isoformat(),

        "system": {
            "cpu_percent": psutil.cpu_percent(
                interval=0.2
            ),

            "memory_percent": memory.percent,

            "memory_used": memory.used,

            "memory_total": memory.total,

            "temperature": get_temperature(),

            "uptime": int(
                datetime.now().timestamp()
                - psutil.boot_time()
            )
        },

        "disk": {
            "root": disk.get("root"),
            "external_drive": disk.get("external_drive")
        },

        "docker": host.get("docker", {})
    })


@app.get("/api/health")
def health():
    return jsonify({
        "status": "ok"
    })
