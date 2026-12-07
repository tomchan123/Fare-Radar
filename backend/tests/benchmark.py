"""Run once against a freshly migrated, empty *_test database."""

import asyncio
import json
import resource
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from statistics import quantiles
from time import perf_counter, sleep

from fastapi.testclient import TestClient

from app.api import app, passwords
from app.config import settings
from app.db import transaction
from app.domain import MockProvider, SearchRequest, Watch, today
from app.pipeline import PROVIDERS, disk_usage, dispatch, queue
from app.watches import save_watch


def benchmark():
    assert settings.mode == "demo"
    with transaction() as conn:
        assert conn.execute("SELECT current_database() AS db").fetchone()["db"].endswith("_test")
        assert not conn.execute("SELECT 1 FROM users LIMIT 1").fetchone(), (
            "Start with an empty test database"
        )
        before = disk_usage(conn)["bytes"]
        conn.execute("""
            INSERT INTO providers (name,enabled,demo,capabilities)
            VALUES ('benchmark_mock',true,true,'{"synthetic":true}')
        """)
        conn.execute("INSERT INTO provider_state (provider) VALUES ('benchmark_mock')")
        PROVIDERS["benchmark_mock"] = MockProvider()
        owner = conn.execute(
            """
            INSERT INTO users (email,password_hash,timezone)
            VALUES ('bench@example.test',%s,'Australia/Adelaide') RETURNING id
        """,
            (passwords.hash("benchmark only password"),),
        ).fetchone()["id"]
        watches = [
            save_watch(
                conn,
                owner,
                Watch(
                    request=SearchRequest(
                        origin="ADL",
                        destination="SIN",
                        departure=today() + timedelta(days=40 + offset),
                    )
                ),
            )
            for offset in range(20)
        ]
        jobs = dispatch(conn)
        assert len(jobs) == 40

    async def drain():
        async with queue.open_async():
            await queue.run_worker_async(
                queues=["collection", "evaluation"],
                concurrency=2,
                wait=False,
                install_signal_handlers=False,
            )

    with TestClient(app) as client, ThreadPoolExecutor(1) as executor:
        assert client.post(
            "/api/v1/session",
            json={
                "email": "bench@example.test",
                "password": "benchmark only password",
            },
        ).is_success
        started = perf_counter()
        worker = executor.submit(asyncio.run, drain())
        latency = []
        while len(latency) < 40 or not worker.done():
            watch = watches[len(latency) % len(watches)]
            before_read = perf_counter()
            assert client.get(f"/api/v1/watches/{watch}/offers").is_success
            latency.append((perf_counter() - before_read) * 1000)
            sleep(0.005)
        worker.result()
        duration = perf_counter() - started

    with transaction() as conn:
        result = conn.execute("""
            SELECT count(*) AS searches,
                   percentile_cont(0.95) WITHIN GROUP (
                       ORDER BY extract(epoch FROM started_at-deferred.at)*1000
                   ) AS queue_wait_p95_ms
            FROM search_runs r JOIN procrastinate_events deferred ON deferred.job_id=r.job_id
            WHERE deferred.type='deferred' AND r.status='SUCCESS_WITH_OFFERS'
        """).fetchone()
        result["observations"] = conn.execute(
            "SELECT count(*) AS total FROM fare_observations"
        ).fetchone()["total"]
        result["database_growth_bytes"] = disk_usage(conn)["bytes"] - before
    result["api_p95_ms"] = round(quantiles(latency, n=20, method="inclusive")[18], 2)
    result["duration_s"] = round(duration, 2)
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    result["python_peak_rss_mib"] = round(rss / (1024**2 if sys.platform == "darwin" else 1024), 2)
    assert result["searches"] == 40 and result["observations"] == 80
    print(json.dumps(result, default=float))


if __name__ == "__main__":
    benchmark()
