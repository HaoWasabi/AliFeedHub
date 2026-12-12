from datetime import datetime
from types import NotImplementedType
from typing import Optional

class ServerDTO:
    def __init__(self, server_id: str, server_name: str, hex_color: str="0x3498DB", is_active: int = 1, created_time: Optional[datetime] = None):
        self.__server_id = server_id
        self.__server_name = server_name
        self.__hex_color = hex_color
        self.__is_active = int(is_active)
        self.__created_time = created_time
        
    def __str__(self) -> str:
        return f"ServerDTO(server_id={self.__server_id}, server_name={self.__server_name}, is_active={self.__is_active})"
    
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ServerDTO):
            return NotImplementedType
        return self.__server_id == other.__server_id and self.__server_name == other.__server_name
    
    def set_server_id(self, server_id: str) -> None:
        self.__server_id = server_id
        
    def set_server_name(self, server_name: str) -> None:
        self.__server_name = server_name
        
    def set_hex_color(self, hex_color: str) -> None:
        self.__hex_color = hex_color
        
    def set_state(self, is_active: int) -> None:
        self.__is_active = int(is_active)

    def set_created_time(self, created_time: datetime) -> None:
        self.__created_time = created_time
        
    def get_server_id(self) -> str:
        return self.__server_id
    
    def get_server_name(self) -> str:
        return self.__server_name
    
    def get_hex_color(self) -> str:
        return self.__hex_color
    
    def get_state(self) -> int:
        return self.__is_active

    def get_created_time(self) -> Optional[datetime]:
        return self.__created_time
    