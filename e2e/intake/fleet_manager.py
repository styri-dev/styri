"""Another system, in a process of its own: it sends its robots an order every few seconds.

    python3 fleet_manager.py <broker port> <serial> [serial ...]
"""

import json
import sys
import time

import paho.mqtt.client as paho

from rig import stamp

port, serials = int(sys.argv[1]), sys.argv[2:]
mqtt = paho.Client(paho.CallbackAPIVersion.VERSION2, client_id="fleet-manager")
mqtt.connect("127.0.0.1", port)
mqtt.loop_start()
n = 0
while True:
    n += 1
    for s in serials:
        nodes = [{"nodeId": f"m{i}", "sequenceId": 2 * i, "released": True, "actions": [],
                  "nodePosition": {"x": 3.0 + i, "y": 4.0, "mapId": "plant-a"}} for i in range(3)]
        edges = [{"edgeId": f"x{i}", "sequenceId": 2 * i + 1, "released": True, "startNodeId": f"m{i}", "endNodeId": f"m{i + 1}",
                  "actions": []} for i in range(2)]
        mqtt.publish(f"uagv/v2/acme/{s}/order", json.dumps({
            "headerId": n, "timestamp": stamp(), "version": "2.1.0", "manufacturer": "acme", "serialNumber": s,
            "orderId": f"fm-{s}-{n}", "orderUpdateId": 0, "nodes": nodes, "edges": edges}))
    time.sleep(4)
