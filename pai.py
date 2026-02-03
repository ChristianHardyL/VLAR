from dotenv import load_dotenv
import os
import requests
import json
import time

# lame just hardcode that shit but fine
load_dotenv()

OUTPUT_FILE = "/var/www/html/val/data.json"

def main():
    if not api_keys:
        print("ERROR: Missing HDEV_API_KEY")
        return

    print(f"Loaded {len(api_keys)} API key(s) - auto rate limiting enabled")

    region, platform, start_index, size = get_query_parameters()

    data = get_v3_leaderboard(region, platform, start_index, size)

    players = data["data"]["players"]

    # Load existing results if any
    all_results = load_existing_results()

    for player in players:
        player_id = f"{player['name']}#{player['tag']}"

        # Skip if already fetched
        if player_id in all_results:
            print(f"Skipping #{player['leaderboard_rank']} {player_id} (cached)")
            continue

        print(f"\n{'='*50}")
        print(f"Processing player {player['leaderboard_rank']}/{len(players)}: {player_id}")
        print(f"{'='*50}")

        pagination = 0
        all_matches = []
        current_season = None

        while True:
            data = get_match_list(region, platform, player["name"], player["tag"], pagination)

            match_list = data.get("data", [])

            if not match_list:
                print("No more matches found")
                break

            print(
                f"pagination={pagination} | "
                f"matches={len(match_list)} | "
                f"first_id={match_list[0]['metadata']['match_id']} | "
                f"last_id={match_list[-1]['metadata']['match_id']}"
            )

            if pagination == 0:
                current_season = match_list[0]["metadata"]["season"]["short"]
                print("Current season:", current_season)

            stop = False
            for match in match_list:
                season = match["metadata"]["season"]["short"]
                if season != current_season:
                    stop = True
                    print(f"Stopping at older season: {season}")
                    break

            all_matches.extend(match_list)
            pagination += 10

            if stop:
                break

        print("Done! Fetching agent stats...")
        agent_stats = get_agent_stats_from_match_list(player["puuid"], all_matches)
        top_three = get_top_three_with_stats(agent_stats)

        print(f'Top 3 agents for player: {player_id}')
        for agent, data in top_three:
            wr = round((data["wins"] / data["games"]) * 100) if data["games"] > 0 else 0
            print(f'  {agent}: {data["games"]} games, {data["wins"]} wins ({wr}%)')
        print("Total matches collected:", len(all_matches))
        print("Unique match IDs:", len({m["metadata"]["match_id"] for m in all_matches}))

        # Store result
        player_result = {
            "rank": player["leaderboard_rank"],
            "name": player["name"],
            "tag": player["tag"],
            "rr": player["rr"],
            "total_matches": len(all_matches),
            "top_agents": [
                {
                    "agent": agent,
                    "games": data["games"],
                    "wins": data["wins"],
                    "winrate": round((data["wins"] / data["games"]) * 100) if data["games"] > 0 else 0
                }
                for agent, data in top_three
            ],
            "all_agents": {
                k: {
                    "games": v["games"],
                    "wins": v["wins"],
                    "winrate": round((v["wins"] / v["games"]) * 100) if v["games"] > 0 else 0
                }
                for k, v in agent_stats.items() if v["games"] > 0
            }
        }

        all_results[player_id] = player_result

        # Save after each player (incremental save)
        save_results(all_results)
        print(f"Saved results for {player_id}")

    print(f"\n{'='*50}")
    print(f"All done! Results saved to {OUTPUT_FILE}")
    print(f"{'='*50}")


def get_top_three_with_stats(agent_stats):
    """Returns top 3 agents by games played, with full stats."""
    return sorted(
        agent_stats.items(),
        key=lambda item: item[1]["games"],
        reverse=True
    )[:3]


def load_existing_results():
    """Load existing results from JSON file if it exists."""
    if os.path.exists(OUTPUT_FILE):
        try:
            with open(OUTPUT_FILE, "r") as f:
                data = json.load(f)
                return data.get("players", {})
        except (json.JSONDecodeError, IOError):
            pass
    return {}


def save_results(all_results):
    """Save all results to JSON file."""
    output = {
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "region": "na",
        "total_players": len(all_results),
        "players": all_results
    }

    os.makedirs(os.path.dirname(OUTPUT_FILE), exist_ok=True)

    with open(OUTPUT_FILE, "w") as f:
        json.dump(output, f, indent=2)


def get_agent_stats_from_match_list(puuid, match_list):
    """Returns dict of agent -> {games, wins} for calculating win rates."""
    agents = [
        "Astra", "Breach", "Brimstone", "Chamber", "Clove", "Cypher",
        "Deadlock", "Fade", "Gekko", "Harbor", "Iso", "Jett", "KAY/O",
        "Killjoy", "Neon", "Omen", "Phoenix", "Raze", "Reyna", "Sage",
        "Skye", "Sova", "Tejo", "Veto", "Viper", "Vyse", "Waylay", "Yoru"
    ]
    stats = {agent: {"games": 0, "wins": 0} for agent in agents}

    for match in match_list:
        # get player by puuid idk
        for player in match.get("players", []):
            if player.get("puuid") == puuid:
                played_agent = player.get("agent", {}).get("name")

                # kinda useless imo unless the api fucks up but just checks if agent isnt in our list of agents
                if played_agent not in stats:
                    continue

                stats[played_agent]["games"] += 1

                # check win
                player_team = player.get("team_id") or player.get("team")
                teams = match.get("teams", [])

                for team in teams:
                    team_id = team.get("team_id") or team.get("team")
                    if team_id == player_team and team.get("won"):
                        stats[played_agent]["wins"] += 1
                        break
                break
    return stats


def load_api_keys():
    """Load all API keys from environment."""
    keys = []
    # Check for HDEV_API_KEY, HDEV_API_KEY2, HDEV_API_KEY3, etc.
    base_key = os.getenv("HDEV_API_KEY")
    if base_key:
        keys.append(base_key)

    i = 2
    while True:
        key = os.getenv(f"HDEV_API_KEY{i}")
        if key:
            keys.append(key)
            i += 1
        else:
            break

    return keys


class KeyRotator:
    """Rotates through multiple API keys with rate limiting."""
    def __init__(self, keys):
        self.keys = keys
        self.index = 0
        self.min_interval = 2.0 # 30 req/min = 1 req per 2 seconds per key
        self.last_used = {key: 0 for key in keys}

    def get_next(self):
        key = self.keys[self.index]
        self.index = (self.index + 1) % len(self.keys)

        # Check if we need to wait for this key
        elapsed = time.time() - self.last_used[key]
        if elapsed < self.min_interval:
            wait_time = self.min_interval - elapsed
            print(f"  Rate limit: waiting {wait_time:.1f}s")
            time.sleep(wait_time)

        self.last_used[key] = time.time()
        return key


# Global key rotator
api_keys = load_api_keys()
key_rotator = KeyRotator(api_keys) if api_keys else None


def get_api_key():
    """Get next API key from rotator."""
    if key_rotator:
        return key_rotator.get_next()
    return os.getenv("HDEV_API_KEY")

def get_query_parameters():
    # useless i hate you dopai
    region = "na"
    platform = "pc"
    start_index = 0
    size = 100
    return region, platform, start_index, size

def get_v3_leaderboard(region, platform, start_index, size):
    # i trust you
    url = f"https://api.henrikdev.xyz/valorant/v3/leaderboard/{region}/{platform}"
    params = {
        "start_index": start_index,
        "size": size,
    }
    headers = {"Authorization": get_api_key()}

    r = requests.get(url, headers=headers, params=params, timeout=30)
    print("HTTP Status:", r.status_code)

    return r.json()

def get_match_list(region, platform, name, tag, pagination):
    # i trust you
    url = f"https://api.henrikdev.xyz/valorant/v4/matches/{region}/{platform}/{name}/{tag}"

    params = {
        "mode": "competitive",
        "size": 10,
        "start": pagination
    }
    headers = {"Authorization": get_api_key()}
    r = requests.get(url, headers=headers, params=params, timeout=30)
    print("HTTP Status:", r.status_code)

    return r.json()

if __name__ == "__main__":
    main()
