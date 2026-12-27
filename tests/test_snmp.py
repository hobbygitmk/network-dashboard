"""SNMP-Treiber gegen den simulierten Switch, auch nach dessen Neustart."""

import asyncio
from pathlib import Path
import subprocess
import sys

from nd.snmp import SnmpDriver
import pytest
import sim


def simulator():
    process = subprocess.Popen(
        [sys.executable, str(Path(sim.__file__))], stdout=subprocess.PIPE, text=True
    )
    process.stdout.readline()
    return process


@pytest.mark.parametrize("v3", [True, False])
def test_poll_and_recover(v3):
    async def run():
        loop = asyncio.get_running_loop()
        config = (
            {"version": "3", "port": sim.POE_PORT, "username": sim.V3_USER, "password": sim.V3_AUTH,
             "priv_password": sim.V3_PRIV, "priv_protocol": "aes"}
            if v3 else {"version": "1", "port": sim.SMALL_PORT, "community": "public"}
        )  # fmt: skip
        driver = SnmpDriver(lambda f, *a: loop.run_in_executor(None, f, *a), {"host": "127.0.0.1", **config})
        process = simulator()
        try:
            data = await driver.poll()
            assert len(data.ports) == (52 if v3 else 16)
            assert data.ports["101" if v3 else "1"].bits == (64 if v3 else 32)
            assert data.fdb[sim.BOX] == ("101" if v3 else "1")
            assert (data.stats["ram"], data.stats["temp"]) == ((45, 38) if v3 else (62, 41.5))
            assert 0 <= data.stats["cpu"] <= 50
            if v3:
                assert data.ports["102"].power == 6.3 and data.ports["105"].power == 0
            process.terminate()
            process.wait()
            with pytest.raises(Exception, match=".+"):
                await driver.poll()
            process = simulator()
            for _ in range(2):  # spätestens die zweite Abfrage muss wieder gelingen
                try:
                    data = await driver.poll()
                    break
                except Exception:  # noqa: BLE001, S112
                    data = None
            assert data and data.ports
        finally:
            process.terminate()
            process.wait()
            await driver.close()

    asyncio.run(run())
