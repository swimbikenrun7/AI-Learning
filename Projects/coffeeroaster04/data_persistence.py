import json
import os
import sys
import uuid
from datetime import datetime
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"
ROAST_RECORDS_PATH = DATA_DIR / "roast_records.json"
ROAST_PROFILES_PATH = DATA_DIR / "roast_profiles.json"
USERS_PATH = DATA_DIR / "users.json"
ROASTERS_PATH = DATA_DIR / "roasters.json"
RELEASE_NOTES_PATH = DATA_DIR / "release_notes.json"


def _save_json(path, data):
    """Write data to path so that an interrupted save never damages the saved file.

    The new contents go to a temporary file beside the real one, which then replaces it
    in a single step: a crash, a full disk, or data that can't be written leaves the
    previous file exactly as it was.
    """
    # The real file, in case the path is a link to it.
    path = Path(path).resolve()
    os.makedirs(path.parent, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with open(temporary, "w") as file:
            json.dump(data, file, indent=4)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def load_roast_records():
    if ROAST_RECORDS_PATH.exists():
        with open(ROAST_RECORDS_PATH, "r") as file:
            try:
                records = json.load(file)
                for record_id in records:
                    records[record_id]["date"] = datetime.strptime(
                        records[record_id]["date"], "%m/%d/%Y"
                    ).strftime("%m/%d/%Y")
                return records
            except json.JSONDecodeError:
                print(
                    "Error: The roast records file is corrupted. Exiting the program."
                )
                sys.exit(1)
    return {}


def save_roast_records(records):
    _save_json(ROAST_RECORDS_PATH, records)


def load_roast_profiles():
    if ROAST_PROFILES_PATH.exists():
        with open(ROAST_PROFILES_PATH, "r") as file:
            try:
                return json.load(file)
            except json.JSONDecodeError:
                print(
                    "Error: The roast profiles file is corrupted. Exiting the program."
                )
                sys.exit(1)
    return {}


def save_roast_profiles(profiles):
    _save_json(ROAST_PROFILES_PATH, profiles)


def load_users():
    if USERS_PATH.exists():
        with open(USERS_PATH, "r") as file:
            try:
                return json.load(file)
            except json.JSONDecodeError:
                print("Error: The users file is corrupted. Exiting the program.")
                sys.exit(1)
    return {}


def save_users(users):
    _save_json(USERS_PATH, users)


def load_roasters():
    if ROASTERS_PATH.exists():
        with open(ROASTERS_PATH, "r") as file:
            try:
                return json.load(file)
            except json.JSONDecodeError:
                print("Error: The roasters file is corrupted. Exiting the program.")
                sys.exit(1)
    return {}


def load_release_notes():
    if RELEASE_NOTES_PATH.exists():
        with open(RELEASE_NOTES_PATH, "r") as file:
            try:
                return json.load(file)
            except json.JSONDecodeError:
                print(
                    "Error: The release notes file is corrupted. Exiting the program."
                )
                sys.exit(1)
    return []


def count_roasts():
    try:
        with open(ROAST_RECORDS_PATH, "r") as file:
            data = json.load(file)
            return len(data)
    except FileNotFoundError:
        return 0
    except json.JSONDecodeError:
        print("Error: The data file is corrupted. Exiting the program.")
        sys.exit(1)
