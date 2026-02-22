"""
database.py
───────────
MongoDB Atlas operations for the Finger Counter Quiz Game.
Handles CRUD operations for question banks and leaderboards.
"""

import os
from datetime import datetime
from typing import Optional, List
from config import mongodb_config

# ══════════════════════════════════════════════════════════════════
#  MONGODB CLIENT
# ══════════════════════════════════════════════════════════════════

_mongo_client = None
_db = None
_mongo_connection_failed = False  # avoid retrying and spamming logs after first auth failure


def _build_mongo_client_kwargs():
    """Build MongoClient kwargs with TLS options that work on Windows + Atlas."""
    from pymongo import MongoClient
    from pymongo.server_api import ServerApi

    kwargs = {
        "server_api": ServerApi("1"),
        "serverSelectionTimeoutMS": 10000,
        "connectTimeoutMS": 10000,
        # Disable OCSP endpoint check; often fixes TLSV1_ALERT_INTERNAL_ERROR on Windows
        "tlsDisableOCSPEndpointCheck": True,
    }
    try:
        import certifi
        kwargs["tlsCAFile"] = certifi.where()
    except ImportError:
        pass
    # Optional: dev-only fallback if SSL still fails (set MONGODB_TLS_ALLOW_INVALID_CERTIFICATES=1)
    if os.getenv("MONGODB_TLS_ALLOW_INVALID_CERTIFICATES", "").strip() in ("1", "true", "yes"):
        kwargs["tlsAllowInvalidCertificates"] = True
    return kwargs


def get_mongo_client():
    """Get or create MongoDB client instance."""
    global _mongo_client, _db, _mongo_connection_failed

    if _mongo_connection_failed:
        return None, None
    if _mongo_client is not None:
        return _mongo_client, _db
    if not mongodb_config.is_configured:
        return None, None

    try:
        from pymongo import MongoClient

        kwargs = _build_mongo_client_kwargs()
        _mongo_client = MongoClient(mongodb_config.uri, **kwargs)
        _db = _mongo_client[mongodb_config.database_name]

        # Test connection
        _mongo_client.admin.command("ping")

    except Exception as e:
        err_str = str(e)
        _mongo_connection_failed = True
        _mongo_client = None
        _db = None
        print(f"[DATABASE] MongoDB connection failed: {e}")
        if "authentication failed" in err_str.lower() or "bad auth" in err_str.lower():
            print(
                "[DATABASE] Auth fix: In Atlas go to Database Access → your user → Edit → Edit password. "
                "Use the new password in .env (MONGODB_URI, or MONGODB_PASSWORD if using separate vars). "
                "If password has special characters, use MONGODB_USER, MONGODB_PASSWORD, MONGODB_CLUSTER instead of MONGODB_URI."
            )
        elif "dns" in err_str.lower() or "does not exist" in err_str.lower():
            print(
                "[DATABASE] DNS fix: The cluster hostname is wrong or not found. "
                "In Atlas: Database → Connect → Drivers → copy the connection string and set MONGODB_URI to that full URI in .env. "
                "The hostname usually looks like cluster0.xxxxx.mongodb.net (from your cluster name in Atlas)."
            )
        return None, None

    return _mongo_client, _db


def get_collection(name: str):
    """Get a collection from the database."""
    _, db = get_mongo_client()
    if db is None:
        return None
    return db[name]


def is_connected() -> bool:
    """Check if MongoDB is connected."""
    client, _ = get_mongo_client()
    if client is None:
        return False
    try:
        client.admin.command('ping')
        return True
    except Exception:
        return False


# ══════════════════════════════════════════════════════════════════
#  QUESTION BANK SCHEMA
# ══════════════════════════════════════════════════════════════════

"""
Question Bank Document Structure:
{
    "_id": ObjectId,
    "name": str,                    # Display name
    "description": str,             # Optional description
    "questions": [                  # Array of question objects
        {
            "question": str,
            "options": [str, str, str, str],
            "answer": int (1-4)
        }
    ],
    "author_id": str,               # Supabase user ID or guest ID
    "author_name": str,             # Display name (email or "Guest")
    "is_public": bool,              # Visible to other users
    "created_at": datetime,
    "updated_at": datetime,
    "play_count": int,              # Number of times played
    "tags": [str],                  # Optional tags for filtering
}
"""

COLLECTION_NAME = "question_banks"


# ══════════════════════════════════════════════════════════════════
#  CRUD OPERATIONS
# ══════════════════════════════════════════════════════════════════

def create_question_bank(
    name: str,
    questions: List[dict],
    author_id: str,
    author_name: str,
    description: str = "",
    is_public: bool = True,
    tags: Optional[List[str]] = None
) -> Optional[str]:
    """
    Create a new question bank.
    
    Returns the inserted document ID as string, or None on failure.
    """
    collection = get_collection(COLLECTION_NAME)
    if collection is None:
        return None
    
    try:
        doc = {
            "name": name,
            "description": description,
            "questions": questions,
            "author_id": author_id,
            "author_name": author_name,
            "is_public": is_public,
            "created_at": datetime.utcnow(),
            "updated_at": datetime.utcnow(),
            "play_count": 0,
            "tags": tags or [],
        }
        
        result = collection.insert_one(doc)
        return str(result.inserted_id)
        
    except Exception as e:
        print(f"[DATABASE] Failed to create question bank: {e}")
        return None


def get_question_bank(bank_id: str) -> Optional[dict]:
    """Get a single question bank by ID."""
    collection = get_collection(COLLECTION_NAME)
    if collection is None:
        return None
    
    try:
        from bson import ObjectId
        doc = collection.find_one({"_id": ObjectId(bank_id)})
        if doc:
            doc["_id"] = str(doc["_id"])
        return doc
    except Exception as e:
        print(f"[DATABASE] Failed to get question bank: {e}")
        return None


def get_public_question_banks(
    limit: int = 50,
    skip: int = 0,
    sort_by: str = "created_at",
    sort_order: int = -1,
    search: Optional[str] = None
) -> List[dict]:
    """
    Get all public question banks.
    
    Args:
        limit: Maximum number of results
        skip: Number of results to skip (for pagination)
        sort_by: Field to sort by ("created_at", "play_count", "name")
        sort_order: 1 for ascending, -1 for descending
        search: Optional search term for name/description
    """
    collection = get_collection(COLLECTION_NAME)
    if collection is None:
        return []
    
    try:
        query = {"is_public": True}
        
        if search:
            query["$or"] = [
                {"name": {"$regex": search, "$options": "i"}},
                {"description": {"$regex": search, "$options": "i"}},
                {"tags": {"$in": [search.lower()]}},
            ]
        
        cursor = collection.find(query).sort(sort_by, sort_order).skip(skip).limit(limit)
        
        results = []
        for doc in cursor:
            doc["_id"] = str(doc["_id"])
            results.append(doc)
        
        return results
        
    except Exception as e:
        print(f"[DATABASE] Failed to get public question banks: {e}")
        return []


def get_user_question_banks(author_id: str, include_private: bool = True) -> List[dict]:
    """Get all question banks created by a specific user."""
    collection = get_collection(COLLECTION_NAME)
    if collection is None:
        return []
    
    try:
        query = {"author_id": author_id}
        if not include_private:
            query["is_public"] = True
        
        cursor = collection.find(query).sort("created_at", -1)
        
        results = []
        for doc in cursor:
            doc["_id"] = str(doc["_id"])
            results.append(doc)
        
        return results
        
    except Exception as e:
        print(f"[DATABASE] Failed to get user question banks: {e}")
        return []


def update_question_bank(
    bank_id: str,
    author_id: str,
    updates: dict
) -> bool:
    """
    Update a question bank.
    Only the author can update their own banks.
    
    Returns True on success.
    """
    collection = get_collection(COLLECTION_NAME)
    if collection is None:
        return False
    
    try:
        from bson import ObjectId
        
        # Remove protected fields from updates
        protected = ["_id", "author_id", "author_name", "created_at", "play_count"]
        safe_updates = {k: v for k, v in updates.items() if k not in protected}
        safe_updates["updated_at"] = datetime.utcnow()
        
        result = collection.update_one(
            {"_id": ObjectId(bank_id), "author_id": author_id},
            {"$set": safe_updates}
        )
        
        return result.modified_count > 0
        
    except Exception as e:
        print(f"[DATABASE] Failed to update question bank: {e}")
        return False


def delete_question_bank(bank_id: str, author_id: str) -> bool:
    """
    Delete a question bank.
    Only the author can delete their own banks.
    
    Returns True on success.
    """
    collection = get_collection(COLLECTION_NAME)
    if collection is None:
        return False
    
    try:
        from bson import ObjectId
        
        result = collection.delete_one(
            {"_id": ObjectId(bank_id), "author_id": author_id}
        )
        
        return result.deleted_count > 0
        
    except Exception as e:
        print(f"[DATABASE] Failed to delete question bank: {e}")
        return False


def increment_play_count(bank_id: str) -> bool:
    """Increment the play count for a question bank."""
    collection = get_collection(COLLECTION_NAME)
    if collection is None:
        return False
    
    try:
        from bson import ObjectId
        
        result = collection.update_one(
            {"_id": ObjectId(bank_id)},
            {"$inc": {"play_count": 1}}
        )
        
        return result.modified_count > 0
        
    except Exception as e:
        print(f"[DATABASE] Failed to increment play count: {e}")
        return False


def toggle_public(bank_id: str, author_id: str) -> Optional[bool]:
    """
    Toggle the public visibility of a question bank.
    
    Returns the new is_public value, or None on failure.
    """
    collection = get_collection(COLLECTION_NAME)
    if collection is None:
        return None
    
    try:
        from bson import ObjectId
        
        # Get current state
        doc = collection.find_one(
            {"_id": ObjectId(bank_id), "author_id": author_id}
        )
        if not doc:
            return None
        
        new_value = not doc.get("is_public", True)
        
        result = collection.update_one(
            {"_id": ObjectId(bank_id), "author_id": author_id},
            {"$set": {"is_public": new_value, "updated_at": datetime.utcnow()}}
        )
        
        if result.modified_count > 0:
            return new_value
        return None
        
    except Exception as e:
        print(f"[DATABASE] Failed to toggle public: {e}")
        return None


# ══════════════════════════════════════════════════════════════════
#  STATISTICS
# ══════════════════════════════════════════════════════════════════

def get_stats() -> dict:
    """Get overall statistics about question banks."""
    collection = get_collection(COLLECTION_NAME)
    if collection is None:
        return {"total": 0, "public": 0, "total_plays": 0}
    
    try:
        total = collection.count_documents({})
        public = collection.count_documents({"is_public": True})
        
        pipeline = [
            {"$group": {"_id": None, "total_plays": {"$sum": "$play_count"}}}
        ]
        agg_result = list(collection.aggregate(pipeline))
        total_plays = agg_result[0]["total_plays"] if agg_result else 0
        
        return {
            "total": total,
            "public": public,
            "total_plays": total_plays,
        }
        
    except Exception as e:
        print(f"[DATABASE] Failed to get stats: {e}")
        return {"total": 0, "public": 0, "total_plays": 0}


def get_popular_banks(limit: int = 10) -> List[dict]:
    """Get the most played question banks."""
    return get_public_question_banks(
        limit=limit,
        sort_by="play_count",
        sort_order=-1
    )


def get_recent_banks(limit: int = 10) -> List[dict]:
    """Get the most recently created question banks."""
    return get_public_question_banks(
        limit=limit,
        sort_by="created_at",
        sort_order=-1
    )


# ══════════════════════════════════════════════════════════════════
#  INITIALIZATION
# ══════════════════════════════════════════════════════════════════

def ensure_indexes():
    """Create indexes for better query performance."""
    collection = get_collection(COLLECTION_NAME)
    if collection is None:
        return
    
    try:
        collection.create_index([("is_public", 1)])
        collection.create_index([("author_id", 1)])
        collection.create_index([("created_at", -1)])
        collection.create_index([("play_count", -1)])
        collection.create_index([("name", "text"), ("description", "text")])
        print("[DATABASE] Question bank indexes created successfully")
    except Exception as e:
        print(f"[DATABASE] Failed to create indexes: {e}")
    
    # Leaderboard indexes
    lb_collection = get_collection(LEADERBOARD_COLLECTION)
    if lb_collection:
        try:
            lb_collection.create_index([("bank_id", 1), ("percentage", -1)])
            lb_collection.create_index([("bank_id", 1), ("user_id", 1)])
            lb_collection.create_index([("user_id", 1)])
            lb_collection.create_index([("participants.user_id", 1)])
            lb_collection.create_index([("team_name", 1)])
            lb_collection.create_index([("created_at", -1)])
            print("[DATABASE] Leaderboard indexes created successfully")
        except Exception as e:
            print(f"[DATABASE] Failed to create leaderboard indexes: {e}")


# ══════════════════════════════════════════════════════════════════
#  LEADERBOARD OPERATIONS
# ══════════════════════════════════════════════════════════════════

"""
Leaderboard Document Structure:
{
    "_id": ObjectId,
    "bank_id": str,                 # Question bank ID
    "bank_name": str,               # Question bank name (for display)
    "user_id": str,                 # Session creator / first participant ID
    "user_name": str,               # Session creator display name
    "score": int,                   # Correct answers
    "total": int,                   # Total questions
    "percentage": int,              # Score percentage (0-100)
    "created_at": datetime,
    "team_name": str (optional),   # Team/session name for collaborative play
    "num_players": int (optional), # 1 = solo, 2-4 = team
    "participants": [               # Optional; list of {user_id, user_name}
        {"user_id": str, "user_name": str},
        ...
    ],
}
"""

LEADERBOARD_COLLECTION = "leaderboard"


def submit_score(
    bank_id: str,
    bank_name: str,
    user_id: str,
    user_name: str,
    score: int,
    total: int,
    team_name: Optional[str] = None,
    num_players: Optional[int] = None,
    participant_ids: Optional[List[str]] = None,
    participant_names: Optional[List[str]] = None,
) -> Optional[str]:
    """
    Submit a score to the leaderboard.
    For team play, pass team_name, num_players, and participant_ids/participant_names.
    
    Returns the inserted document ID as string, or None on failure.
    """
    collection = get_collection(LEADERBOARD_COLLECTION)
    if collection is None:
        return None
    
    try:
        percentage = int(score / total * 100) if total > 0 else 0
        
        doc = {
            "bank_id": bank_id,
            "bank_name": bank_name,
            "user_id": user_id,
            "user_name": user_name,
            "score": score,
            "total": total,
            "percentage": percentage,
            "created_at": datetime.utcnow(),
        }
        
        if team_name:
            doc["team_name"] = team_name
        if num_players is not None:
            doc["num_players"] = num_players
        if participant_ids and participant_names:
            doc["participants"] = [
                {"user_id": pid, "user_name": pname}
                for pid, pname in zip(participant_ids, participant_names)
            ]
        elif participant_names:
            doc["participants"] = [
                {"user_id": participant_ids[i] if participant_ids and i < len(participant_ids) else "guest", "user_name": pname}
                for i, pname in enumerate(participant_names)
            ]
        
        result = collection.insert_one(doc)
        return str(result.inserted_id)
        
    except Exception as e:
        print(f"[DATABASE] Failed to submit score: {e}")
        return None


def get_leaderboard(bank_id: str, limit: int = 20) -> List[dict]:
    """
    Get the leaderboard for a specific question bank.
    Returns top scores sorted by percentage (descending), then by date (ascending for ties).
    """
    collection = get_collection(LEADERBOARD_COLLECTION)
    if collection is None:
        return []
    
    try:
        cursor = collection.find(
            {"bank_id": bank_id}
        ).sort([
            ("percentage", -1),
            ("created_at", 1)
        ]).limit(limit)
        
        results = []
        for doc in cursor:
            doc["_id"] = str(doc["_id"])
            results.append(doc)
        
        return results
        
    except Exception as e:
        print(f"[DATABASE] Failed to get leaderboard: {e}")
        return []


def get_user_scores(user_id: str, limit: int = 20) -> List[dict]:
    """Get all scores for a specific user across all question banks (solo + team where they participated)."""
    collection = get_collection(LEADERBOARD_COLLECTION)
    if collection is None:
        return []
    
    try:
        cursor = collection.find(
            {"$or": [
                {"user_id": user_id},
                {"participants.user_id": user_id}
            ]}
        ).sort("created_at", -1).limit(limit)
        
        results = []
        for doc in cursor:
            doc["_id"] = str(doc["_id"])
            results.append(doc)
        
        return results
        
    except Exception as e:
        print(f"[DATABASE] Failed to get user scores: {e}")
        return []


def get_user_best_score(user_id: str, bank_id: str) -> Optional[dict]:
    """Get a user's best score for a specific question bank."""
    collection = get_collection(LEADERBOARD_COLLECTION)
    if collection is None:
        return None
    
    try:
        doc = collection.find_one(
            {"user_id": user_id, "bank_id": bank_id},
            sort=[("percentage", -1)]
        )
        if doc:
            doc["_id"] = str(doc["_id"])
        return doc
        
    except Exception as e:
        print(f"[DATABASE] Failed to get user best score: {e}")
        return None


def get_user_rank(user_id: str, bank_id: str) -> Optional[int]:
    """Get a user's rank on a specific leaderboard (1-indexed)."""
    collection = get_collection(LEADERBOARD_COLLECTION)
    if collection is None:
        return None
    
    try:
        # Get user's best score
        user_best = get_user_best_score(user_id, bank_id)
        if not user_best:
            return None
        
        # Count how many scores are better
        better_count = collection.count_documents({
            "bank_id": bank_id,
            "percentage": {"$gt": user_best["percentage"]}
        })
        
        return better_count + 1
        
    except Exception as e:
        print(f"[DATABASE] Failed to get user rank: {e}")
        return None


def get_global_leaderboard(limit: int = 20) -> List[dict]:
    """
    Get a global leaderboard across all question banks.
    Aggregates best scores per user per bank.
    """
    collection = get_collection(LEADERBOARD_COLLECTION)
    if collection is None:
        return []
    
    try:
        pipeline = [
            {"$sort": {"percentage": -1, "created_at": 1}},
            {"$group": {
                "_id": {"user_id": "$user_id", "bank_id": "$bank_id"},
                "best_score": {"$first": "$$ROOT"}
            }},
            {"$replaceRoot": {"newRoot": "$best_score"}},
            {"$sort": {"percentage": -1, "created_at": 1}},
            {"$limit": limit}
        ]
        
        results = list(collection.aggregate(pipeline))
        for doc in results:
            doc["_id"] = str(doc["_id"])
        
        return results
        
    except Exception as e:
        print(f"[DATABASE] Failed to get global leaderboard: {e}")
        return []


def get_leaderboard_stats(bank_id: str) -> dict:
    """Get statistics for a specific leaderboard."""
    collection = get_collection(LEADERBOARD_COLLECTION)
    if collection is None:
        return {"total_plays": 0, "unique_players": 0, "avg_score": 0}
    
    try:
        pipeline = [
            {"$match": {"bank_id": bank_id}},
            {"$group": {
                "_id": None,
                "total_plays": {"$sum": 1},
                "unique_players": {"$addToSet": "$user_id"},
                "avg_percentage": {"$avg": "$percentage"}
            }}
        ]
        
        result = list(collection.aggregate(pipeline))
        if result:
            return {
                "total_plays": result[0]["total_plays"],
                "unique_players": len(result[0]["unique_players"]),
                "avg_score": int(result[0]["avg_percentage"] or 0)
            }
        
        return {"total_plays": 0, "unique_players": 0, "avg_score": 0}
        
    except Exception as e:
        print(f"[DATABASE] Failed to get leaderboard stats: {e}")
        return {"total_plays": 0, "unique_players": 0, "avg_score": 0}


if __name__ == "__main__":
    # CLI diagnostic tool
    print("=" * 60)
    print("  MongoDB Connection Test")
    print("=" * 60)
    
    if not mongodb_config.is_configured:
        print("\n[ERROR] MongoDB is not configured. Set MONGODB_URI in .env")
    else:
        print(f"\n[INFO] Connecting to MongoDB...")
        
        if is_connected():
            print("[SUCCESS] Connected to MongoDB!")
            
            stats = get_stats()
            print(f"\n[INFO] Database Stats:")
            print(f"  - Total question banks: {stats['total']}")
            print(f"  - Public banks: {stats['public']}")
            print(f"  - Total plays: {stats['total_plays']}")
            
            ensure_indexes()
        else:
            print("[ERROR] Failed to connect to MongoDB")
    
    print("\n" + "=" * 60)
