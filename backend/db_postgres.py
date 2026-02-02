
import os
import logging
import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from dotenv import load_dotenv
import time
import atexit

load_dotenv()

# Configure Logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger("PostgresManager")

class PostgresManager:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(PostgresManager, cls).__new__(cls)
            cls._instance._initialize()
        return cls._instance

    def _initialize(self):
        """Initialize the Postgres Connection Pool"""
        db_host = os.getenv('DB_HOST')
        db_port = os.getenv('DB_PORT', '5432')
        db_user = os.getenv('DB_USER', 'postgres')
        db_pass = os.getenv('DB_PASSWORD')
        db_name = os.getenv('DB_NAME', 'postgres')
        
        # Connection string for psycopg v3
        self.conn_info = f"host={db_host} port={db_port} user={db_user} password={db_pass} dbname={db_name} sslmode=require"
        
        pool_size = int(os.getenv('DB_POOL_SIZE', '10'))
        
        try:
            self.pool = ConnectionPool(
                self.conn_info,
                min_size=1,
                max_size=pool_size,
                max_idle=30,
                num_workers=3,
                kwargs={"row_factory": dict_row}
            )
            logger.info(f"Postgres Connection Pool initialized for {db_host}")
        except Exception as e:
            logger.error(f"Failed to initialize Postgres Pool: {e}")
            self.pool = None

    def execute_query(self, query, params=None):
        if not self.pool:
            self._initialize()
            if not self.pool: return None

        # Handle placeholders: only replace ? if it appears to be a placeholder
        # MySQL/Postgres use %s. Existing code might use %s already.
        if '?' in query:
            query = query.replace('?', '%s')
        
        # Escape existing % that are NOT placeholders if they are followed by date format chars etc.
        # But this is tricky. For now, let's assume queries will be updated to PG syntax.
        
        # Handle simple SQLite/PG compatibility
        query = query.replace('SUBSTR(', 'SUBSTRING(')
        # Handle strftime('%%s', ...) if it was escaped, or handle the error
        
        try:
            with self.pool.connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(query, params or ())
                    try:
                        result = cur.fetchall()
                        return result
                    except psycopg.ProgrammingError:
                        # No results (e.g. UPDATE/INSERT without RETURNING)
                        return None
        except Exception as e:
            logger.error(f"Query failed: {e}\nQuery: {query}")
            return None

    def execute_update(self, query, params=None, is_script=False):
        if not self.pool:
            self._initialize()
            if not self.pool: return None

        query = query.replace('?', '%s')
        
        # Handle MySQL/Postgres mismatch: INSERT IGNORE -> INSERT ... ON CONFLICT DO NOTHING
        # This is hard to do via regex reliably, but we can try common ones if needed.
        # However, it's better if callers use proper SQL.
        
        try:
            with self.pool.connection() as conn:
                with conn.cursor() as cur:
                    if is_script:
                        # psycopg doesn't have an 'executescript' but can execute multiple statements
                        cur.execute(query)
                    else:
                        cur.execute(query, params or ())
                    
                    affected = cur.rowcount
                    last_id = None
                    
                    if "RETURNING" in query.upper():
                        try:
                            # If the query had RETURNING, fetch the result
                            res = cur.fetchone()
                            if res:
                                # Prioritize 'id' or first column
                                if 'id' in res:
                                    last_id = res['id']
                                elif isinstance(res, dict):
                                    last_id = list(res.values())[0]
                        except:
                            pass

                    return {"last_id": last_id, "affected": affected}
        except Exception as e:
            logger.error(f"Update failed: {e}\nQuery: {query}")
            raise e

    def execute_transaction(self, queries_list):
        if not self.pool:
            self._initialize()
            if not self.pool: return False
            
        try:
            with self.pool.connection() as conn:
                with conn.cursor() as cur:
                    for query, params in queries_list:
                        cur.execute(query.replace('?', '%s'), params or ())
                conn.commit()
            return True
        except Exception as e:
            logger.error(f"Transaction failed: {e}")
            return False

    def init_database(self, schema_file):
        if not os.path.exists(schema_file):
            logger.error(f"Schema file not found: {schema_file}")
            return False
            
        try:
            with open(schema_file, 'r', encoding='utf-8') as f:
                sql = f.read()
            # Basic cleanup for MySQL to Postgres translation if it's database_setup.sql
            if "CREATE DATABASE" in sql:
                # PostgreSQL doesn't like USE or CREATE DATABASE from within a connection usually
                sql = sql.replace('USE `debug_marathon_v3`;', '')
                sql = sql.replace('CREATE DATABASE IF NOT EXISTS `debug_marathon_v3` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;', '')
            
            # Remove backticks
            sql = sql.replace('`', '"')
            
            # Handle AUTO_INCREMENT -> SERIAL (Simplified)
            import re
            sql = re.sub(r'INT\(\d+\) NOT NULL AUTO_INCREMENT', 'SERIAL', sql, flags=re.IGNORECASE)
            sql = re.sub(r'INT NOT NULL AUTO_INCREMENT', 'SERIAL', sql, flags=re.IGNORECASE)
            sql = re.sub(r'AUTO_INCREMENT', 'SERIAL', sql, flags=re.IGNORECASE)
            
            # Handle ENGINE=InnoDB
            sql = re.sub(r'ENGINE=InnoDB.*?;', ';', sql, flags=re.IGNORECASE)
            sql = re.sub(r'CHARACTER SET.*?;', ';', sql, flags=re.IGNORECASE)
            sql = re.sub(r'COLLATE.*?;', ';', sql, flags=re.IGNORECASE)

            self.execute_update(sql, is_script=True)
            logger.info("Database initialized successfully (Postgres).")
            return True
        except Exception as e:
            logger.error(f"init_db failed: {e}")
            return False

    def close(self):
        if self.pool:
            self.pool.close()
            self.pool = None

postgres_manager = PostgresManager()
atexit.register(postgres_manager.close)
