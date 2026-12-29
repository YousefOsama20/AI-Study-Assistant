from qdrant_client import QdrantClient, models
from ..VectorDBInterface import VectorDBInterface 
from ..VectorDBEnums import DistanceMetricsEnum
import logging
from typing import List
from models.db_schemes import RetrievedDocument

class QdrantDB(VectorDBInterface):

    def __init__(self, db_path: str, distance_method: str):
        
        self.client = None  
        self.db_path = db_path
        self.distance_method = None

        if distance_method == DistanceMetricsEnum.COSINE.value:
            self.distance_method = models.Distance.COSINE
        elif distance_method == DistanceMetricsEnum.DOT.value:
            self.distance_method = models.Distance.DOT

        self.logger = logging.getLogger(__name__)


    def connect(self):

        self.client = QdrantClient(path= self.db_path)
        
    def disconnect(self):
        if self.client is not None:
            self.client.close()
        self.client = None

    def is_collection_exists(self, collection_name:str) -> bool:

        return self.client.collection_exists(collection_name=collection_name)

    def list_all_collections(self) -> List:
        
        return self.client.get_collections()
    
    def get_collection_info(self, collection_name: str) -> dict:

        return self.client.get_collection(collection_name=collection_name)

    def delete_collection(self, collection_name: str):
        
        if self.is_collection_exists(collection_name=collection_name):
            return self.client.delete_collection(collection_name=collection_name)

    def create_collection(self, collection_name: str, embedding_size: int, do_reset: bool=False, metadata=None):

        if do_reset:
            _ = self.delete_collection(collection_name=collection_name)
        
        if  not self.is_collection_exists(collection_name=collection_name):

            _ = self.client.create_collection(
                collection_name=collection_name,
                metadata=metadata,
                vectors_config=models.VectorParams(
                    size=embedding_size, 
                    distance=self.distance_method
                )
            )
            return True
        return False

    def insert_one(self, collection_name: str, text: str, vector: list,
                         metadata: dict = None, 
                         record_id: str = None):
        
        if not self.is_collection_exists(collection_name=collection_name):
            self.logger.error(f"Can not insert new record to non-existed collection: {collection_name}")
            return False
        
        try:
            _ = self.client.upsert(
                collection_name=collection_name,
                points=[
                    models.PointStruct(
                        id=record_id,
                        vector=vector,
                        payload={
                            "text": text, "metadata": metadata
                        }
                    )
                ]
            )
        except Exception as e:
            self.logger.error(f"Error while inserting batch: {e}")
            return False

        return True

    def insert_many(self, collection_name: str, texts: list, 
                          vectors: list, metadata: list = None, 
                          record_ids: list = None, batch_size: int = 50):
        
        if metadata is None:
            metadata = [None] * len(texts)

        if record_ids is None:
            record_ids = list(range(0, len(texts)))

        for i in range(0, len(texts), batch_size):
            batch_end = i + batch_size

            batch_texts = texts[i:batch_end]
            batch_vectors = vectors[i:batch_end]
            batch_metadata = metadata[i:batch_end]
            batch_record_ids = record_ids[i:batch_end]

            batch_records = [
                models.PointStruct(
                    id=batch_record_ids[x],
                    vector=batch_vectors[x],
                    payload={
                        "text": batch_texts[x], "metadata": batch_metadata[x]
                    }
                )
                for x in range(len(batch_texts))
            ]

            try:
                _ = self.client.upsert(
                    collection_name=collection_name,
                    points=batch_records,
                )
            except Exception as e:
                self.logger.error(f"Error while inserting batch: {e}")
                return False

        return True

    def delete_points(self, collection_name, ids):
        if ids:
            self.client.delete(collection_name, points_selector=models.PointIdsList(points=ids), wait=True)

    def remove_stale(self, collection_name, active_ids):
        """Find legacy points and missing UUIDs without replacing newer embeddings."""
        missing = active_ids.copy()
        stale, numeric = [], []
        offset = None
        while True:
            points, offset = self.client.scroll(
                collection_name, offset=offset, limit=256, with_payload=False, with_vectors=False,
            )
            for point in points:
                if isinstance(point.id, int):
                    numeric.append(point.id)
                elif str(point.id) not in active_ids:
                    stale.append(point.id)
                else:
                    missing.discard(str(point.id))
            if offset is None:
                break
        self.delete_points(collection_name, stale)
        if not numeric:
            return [], missing
        return self.client.retrieve(collection_name, ids=numeric, with_payload=True, with_vectors=True), missing

    def search_by_vector(self, collection_name: str, vector: list, limit: int = 5):

        if not self.is_collection_exists(collection_name):
            return []
        results = self.client.query_points(
            collection_name=collection_name,
            query=vector,
            limit=limit
        ).points

        if not results or len(results) == 0:
            return None
        
        documents = []
        for result in results:
            metadata = result.payload.get("metadata") or {}
            page = metadata.get("page_number")
            if page is None and isinstance(metadata.get("page"), int):
                page = metadata["page"] + 1
            documents.append(RetrievedDocument(
                score=result.score, text=result.payload["text"],
                title=metadata.get("title"), asset_id=metadata.get("asset_id"),
                file_id=metadata.get("file_id"), page_number=page,
                image_ids=metadata.get("image_ids", []),
                placement_ids=metadata.get("placement_ids", []),
            ))
        return documents
