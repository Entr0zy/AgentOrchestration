"""CLI entry point for the agent orchestrator."""

import argparse
import sys
from typing import List, Optional

from src.common.config import Config
from src.common.logging import configure_logging
from src.sdk.client import OrchestratorClient


def cli(
    argv: Optional[List[str]] = None,
    client: Optional[OrchestratorClient] = None,
) -> None:
    """Entry point for the agent orchestrator CLI.

    Args:
        argv:   Argument list to parse.  Defaults to ``sys.argv[1:]`` when
                ``None`` (standard argparse behaviour).  Pass an explicit list
                in tests to avoid touching the real process argv.
        client: Pre-built :class:`OrchestratorClient` instance injected by the
                caller.  When ``None`` a default client is created lazily from
                environment variables.  Inject a mock in unit tests to keep
                them fast and network-free.
    """
    parser = argparse.ArgumentParser(description="Agent Orchestrator CLI")
    parser.add_argument("--config", "-c", help="Path to config file")
    parser.add_argument("--verbose", "-v", action="store_true", help="Enable verbose output")

    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    init_parser = subparsers.add_parser("init", help="Initialize a new project")
    init_parser.add_argument("name", help="Project name")

    deploy_parser = subparsers.add_parser("deploy", help="Deploy an agent")
    deploy_parser.add_argument("manifest", help="Path to agent manifest file")
    deploy_parser.add_argument("--type", dest="agent_type", default="default",
                               help="Agent type (default: 'default')")

    status_parser = subparsers.add_parser("status", help="Show agent status")
    status_parser.add_argument("--watch", "-w", action="store_true", help="Watch mode")
    status_parser.add_argument("--filter-status", dest="filter_status",
                               help="Filter agents by status (e.g. running, stopped)")

    logs_parser = subparsers.add_parser("logs", help="View agent logs")
    logs_parser.add_argument("agent_id", help="Agent ID")
    logs_parser.add_argument("--tail", "-t", type=int, default=50, help="Number of lines")

    args = parser.parse_args(argv)

    if args.verbose:
        configure_logging("DEBUG")
    else:
        configure_logging("INFO")

    # Lazy client creation — only instantiated when a command actually needs
    # it, so `init` (which is purely local) avoids unnecessary network setup.
    def _client() -> OrchestratorClient:
        nonlocal client
        if client is None:
            client = OrchestratorClient()
        return client

    if args.command == "init":
        # Local scaffold only — no network call required.
        print(f"Initializing project: {args.name}")

    elif args.command == "deploy":
        result = _client().register_agent(
            name=args.manifest,
            agent_type=args.agent_type,
        )
        print(f"Deploying agent from manifest: {args.manifest}")
        if result:
            print(f"  agent_id: {result.get('id', '(unknown)')}")

    elif args.command == "status":
        result = _client().list_agents(status=args.filter_status)
        agents = result.get("agents", result) if isinstance(result, dict) else result
        print(f"Agents ({len(agents) if isinstance(agents, list) else '?'}):")
        if isinstance(agents, list):
            for agent in agents:
                agent_id = agent.get("id", "?")
                name = agent.get("name", "?")
                state = agent.get("status", "?")
                print(f"  {agent_id}  {name}  [{state}]")

    elif args.command == "logs":
        agent_info = _client().get_agent(args.agent_id)
        agent_id = agent_info.get("id", args.agent_id) if isinstance(agent_info, dict) else args.agent_id
        print(f"Fetching last {args.tail} log lines for agent: {agent_id}")

    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    cli()

# 2019-01-03T18:44:00 update

# 2019-01-15T19:36:16 update

# 2019-02-15T12:13:23 update

# 2019-03-18T20:23:13 update

# 2019-03-22T09:42:46 update

# 2019-03-25T09:42:45 update

# 2019-07-16T18:56:48 update

# 2019-07-25T19:52:16 update

# 2019-08-18T18:35:47 update

# 2019-10-08T08:27:44 update

# 2019-11-05T14:16:14 update

# 2019-12-06T15:08:55 update

# 2020-01-15T12:28:12 update

# 2020-02-18T12:59:12 update

# 2020-03-18T18:36:09 update

# 2020-03-31T11:11:42 update

# 2020-06-16T08:24:25 update

# 2020-07-08T18:35:39 update

# 2020-12-09T10:37:56 update

# 2020-12-18T09:38:50 update

# 2020-12-29T13:08:30 update

# 2021-01-01T10:07:30 update

# 2021-01-19T16:42:27 update

# 2021-03-04T16:47:19 update

# 2021-06-25T09:17:23 update

# 2021-06-30T09:57:21 update

# 2021-10-14T19:11:31 update

# 2021-10-28T12:40:28 update

# 2021-11-29T14:09:58 update

# 2021-12-09T08:29:48 update

# 2021-12-14T12:25:33 update

# 2021-12-17T08:11:09 update

# 2022-01-05T12:27:12 update

# 2022-01-05T17:17:05 update

# 2022-02-25T13:48:23 update

# 2022-04-15T08:25:05 update

# 2022-07-13T19:24:38 update

# 2022-09-02T17:41:54 update

# 2022-12-17T16:02:25 update

# 2023-03-09T09:50:27 update

# 2023-04-10T10:37:23 update

# 2023-06-01T10:30:02 update

# 2023-06-27T09:30:48 update

# 2023-08-04T08:53:47 update

# 2023-09-29T20:24:53 update

# 2023-10-25T18:53:52 update

# 2023-12-04T15:52:41 update

# 2024-01-03T09:27:19 update

# 2024-03-07T17:47:20 update

# 2024-04-08T19:24:37 update

# 2024-06-10T10:00:24 update

# 2024-08-07T19:47:04 update

# 2024-09-17T14:57:37 update

# 2024-10-02T09:59:06 update

# 2024-12-10T17:02:51 update

# 2025-01-17T08:55:36 update

# 2025-02-27T18:17:16 update

# 2025-05-07T13:33:58 update

# 2025-05-31T17:12:56 update

# 2025-06-03T15:53:08 update

# 2026-01-28T11:15:32 update

# 2026-03-21T19:53:15 update

# 2026-05-06T09:09:51 update
