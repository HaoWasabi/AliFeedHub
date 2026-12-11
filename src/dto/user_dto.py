class UserDTO:
    def __init__(self, user_id: str, account_id: str, user_name: str, is_active = True):
        self.__user_id = user_id
        self.__account_id = account_id
        self.__user_name = user_name
        self.__is_active = is_active
        
    def __str__(self) -> str:
        return f'''UserDTO(user_id={self.__user_id}, 
            account_id={self.__account_id}, user_name={self.__user_name},
            user_name={self.__user_name},
            is_active={self.__is_active})'''

    def set_account_id(self, account_id: str) -> None:
        self.__account_id = account_id
        
    def set_user_name(self, user_name: str) -> None:
        self.__user_name = user_name

    def set_state(self, is_active: bool) -> None:
        self.__is_active = is_active

    def get_user_id(self) -> str:
        return self.__user_id
    
    def get_account_id(self) -> str:
        return self.__account_id
    
    def get_user_name(self) -> str:
        return self.__user_name

    def get_state(self) -> bool:
        return self.__is_active