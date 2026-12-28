from .BassController import BassController
from models.db_schemes import Project
from stores.llm.LLMEnums import DocumentTypeEnum
import re

class NLPController(BassController):

    def __init__(self,generation_client,embedding_client,vectordb_client, template_parser=None):
        super().__init__()
        self.generation_client = generation_client
        self.embedding_client = embedding_client
        self.vectordb_client = vectordb_client
        self.template_parser = template_parser

    @classmethod
    async def create_instance(cls, vectordb_client, embedding_client, generation_client):
        return cls(
            generation_client=generation_client,
            embedding_client=embedding_client,
            vectordb_client=vectordb_client,
        )

    def create_collection_name(self, project_id):
        return f"collection_{project_id}".strip()
 
    def reset_vector_db_collection(self,project : Project):

        collection_name = self.create_collection_name(project.project_id)
        return self.vectordb_client.delete_collection(collection_name=collection_name)
        
    def get_vector_db_collection_info(self,project: Project):

        collection_name = self.create_collection_name(project.project_id)
        collection_info= self.vectordb_client.get_collection_info(collection_name=collection_name)

        return collection_info.model_dump(mode="json")

    def search_vector_db_collection(self, project: Project, text: str, limit: int = 10):

        # step1: get collection name
        collection_name = self.create_collection_name(project.project_id)

        # step2: get text embedding vector
        vector = self.embedding_client.embed_text(text=text, 
                                                 document_type=DocumentTypeEnum.QUERY.value)

        if not vector or len(vector) == 0:
            return False

        # step3: do semantic search
        results = self.vectordb_client.search_by_vector(
            collection_name=collection_name,
            vector=vector,
            limit=limit
        )

        if not results:
            return False

        return results
    
    def answer_rag_question(self, project: Project, query: str, limit: int = 10):
        
        # step1: retrieve related documents
        retrieved_documents = self.search_vector_db_collection(
            project=project,
            text=query,
            limit=limit,
        )

        return self.answer_from_documents(query, retrieved_documents)

    def answer_from_documents(self, query, retrieved_documents):
        if not retrieved_documents:
            return None, None, None
        
        # step2: Construct LLM prompt
        system_prompt = self.template_parser.get("rag", "system_prompt")

        documents_prompts = "\n".join([
            self.template_parser.get("rag", "document_prompt", {
                    "doc_num": idx + 1,
                    "title": doc.title or doc.file_id or "?",
                    "page_number": doc.page_number or "?",
                    "chunk_text": self.generation_client.process_text(doc.text),
            })
            for idx, doc in enumerate(retrieved_documents)
        ])

        footer_prompt = self.template_parser.get(
            "rag",
            "footer_prompt",
            {
                "query": query
            }
        )
        # step3: Construct Generation Client Prompts
        chat_history = [
            self.generation_client.construct_prompt(
                prompt=system_prompt,
                role=self.generation_client.enums.SYSTEM.value,
            )
        ]

        full_prompt = "\n\n".join([ documents_prompts,  footer_prompt])

        # step4: Retrieve the Answer
        answer = self.generation_client.generate_text(
            prompt=full_prompt,
            chat_history=chat_history
        )

        if answer:
            # Citation numbers refer only to this request's ordered excerpts.
            def validate(match):
                number = int(match[1])
                return f"[{number}]" if 1 <= number <= len(retrieved_documents) else ""

            answer = re.sub(r"\[(\d{1,9})\]", validate, answer).strip()
        return answer, full_prompt, chat_history
