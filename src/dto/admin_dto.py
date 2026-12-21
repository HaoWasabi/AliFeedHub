from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass
class AdminDTO:
    username: str
    password_hash: str
    created_time: Optional[datetime] = None
