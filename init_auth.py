"""Generate auth_config.yaml for streamlit-authenticator.

Run once:  python init_auth.py
It prompts for a username/password and writes auth_config.yaml (gitignored).
Copy auth_config.yaml to your host's secrets or bake it into the HF Space.
"""

import getpass

import yaml
from streamlit_authenticator import Hasher


def main() -> None:
    username = input("Username: ").strip()
    password = getpass.getpass("Password: ")
    name = input("Display name: ").strip() or username

    credentials = {
        "usernames": {
            username: {
                "email": f"{username}@localhost",
                "name": name,
                "password": Hasher([password]).generate(),
            }
        }
    }
    cookie = {
        "expiry_days": 30,
        "key": "jobhub_auth",
        "name": "jobhub_auth_cookie",
    }
    preauthorized = {"emails": [], "usernames": []}
    options = {"cookie_name": "jobhub_auth"}

    config = {
        "credentials": credentials,
        "cookie": cookie,
        "preauthorized": preauthorized,
        "options": options,
    }

    with open("auth_config.yaml", "w") as f:
        yaml.safe_dump(config, f)
    print("Wrote auth_config.yaml — keep it secret, do not commit.")


if __name__ == "__main__":
    main()
