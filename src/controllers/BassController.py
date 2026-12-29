from helpers.config import get_settings, Settings
import os 
import random
import string

class BassController:

    def __init__(self):
        self.app_setting = get_settings()
        
        self.base_dir = os.path.dirname( os.path.dirname(__file__) )
        self.files_dir = str(self.app_setting.documents)
        self.database_dir = str(self.app_setting.data_root / ("indexes" if self.app_setting.desktop else "database"))

    def generate_random_string(self, length: int = 8) -> str:
        return ''.join(random.choices(string.ascii_letters + string.digits, k=length))

    def get_database_path(self, db_name: str):

        if self.app_setting.desktop:
            db_name = "qdrant"
        database_path = os.path.join(self.database_dir, db_name)

        os.makedirs(database_path, exist_ok=True)

        return database_path
