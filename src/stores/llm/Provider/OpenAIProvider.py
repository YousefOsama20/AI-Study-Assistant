from ..LLMInterface import LLMInterface
from ..LLMEnums import OpenAIEnums
from openai import OpenAI
import logging
import math
from fastapi import HTTPException

class OpenAIProvider(LLMInterface):

    def __init__(self, api_key: str, base_url: str=None,
                       default_input_max_characters: int=1000,
                       default_generation_max_output_tokens: int=1000,
                       default_generation_temperature: float=0.1):
        
        self.api_key = api_key
        self.base_url = base_url

        self.default_input_max_characters = default_input_max_characters
        self.default_generation_max_output_tokens = default_generation_max_output_tokens
        self.default_generation_temperature = default_generation_temperature

        self.generation_model_id = None

        self.embedding_model_id = None
        self.embedding_size = None

        self.client = OpenAI(  
            api_key = self.api_key if self.api_key else "dummy_key",
            base_url = self.base_url if self.base_url else None
        )
        self.enums = OpenAIEnums
        self.logger = logging.getLogger(__name__)

    def set_generation_model(self, model_id: str):
        self.generation_model_id = model_id

    def set_embedding_model(self, model_id: str, embedding_size: int):
        self.embedding_model_id = model_id
        self.embedding_size = embedding_size

    def process_text(self, text: str):
        return text[:self.default_input_max_characters].strip()

    def generate_text(self, prompt: str, chat_history: list=None, max_output_tokens: int=None,
                            temperature: float = None):
        
        if not self.client:
            self.logger.error("OpenAI client was not set")
            return None

        if not self.generation_model_id:
            self.logger.error("Generation model for OpenAI was not set")
            return None
        
        max_output_tokens = max_output_tokens if max_output_tokens else self.default_generation_max_output_tokens
        temperature = temperature if temperature else self.default_generation_temperature

        chat_history = list(chat_history or [])
        chat_history.append(
            self.construct_prompt(prompt=prompt, role=OpenAIEnums.USER.value)
        )

        try:
            response = self.client.chat.completions.create(
                model = self.generation_model_id,
                messages = chat_history,
                max_tokens = max_output_tokens,
                temperature = temperature
            )
        except Exception as error:
            messages = {401: "Invalid API key. Check Settings.", 403: "Access denied for this model.",
                        402: "Insufficient provider credits.", 429: "Rate limit reached. Try again later.",
                        400: "Check the model ID and request settings.", 404: "Model unavailable.",
                        503: "Model temporarily unavailable."}
            status = getattr(error, "status_code", None)
            detail = messages.get(status, "Provider request failed." if status else "Network failure. Check your connection.")
            raise HTTPException(502, detail) from None

        if not response or not response.choices or len(response.choices) == 0 or not response.choices[0].message:
            self.logger.error("Error while generating text with OpenAI")
            return None

        return response.choices[0].message.content


    def embed_text(self, text: str, document_type: str = None):
        
        if not self.client:
            self.logger.error("OpenAI client was not set")
            return None

        if not self.embedding_model_id:
            self.logger.error("Embedding model for OpenAI was not set")
            return None
        
        options = {}
        if self.base_url == "https://openrouter.ai/api/v1":
            options["encoding_format"] = "float"
            if self.embedding_model_id.startswith("perplexity/"):
                options["extra_body"] = {"input_type": document_type}
        try:
            response = self.client.embeddings.create(
                model=self.embedding_model_id, input=text, **options,
            )
            vector = response.data[0].embedding
            if not vector or not all(math.isfinite(value) for value in vector):
                raise ValueError()
        except Exception as error:
            messages = {401: "Invalid API key.", 403: "Embedding access denied.",
                        402: "Insufficient credits.", 429: "Embedding rate limit reached.",
                        400: "Check the embedding model and input.", 404: "Embedding model unavailable.",
                        503: "Embedding model temporarily unavailable."}
            status = getattr(error, "status_code", None)
            detail = messages.get(status, "Embedding connection failed." if not status else "Embedding failed.")
            raise HTTPException(502, detail) from None
        if len(vector) != self.embedding_size:
            raise HTTPException(502, "Embedding size mismatch. Check the model dimensions in Settings.")
        return vector

    def construct_prompt(self, prompt: str, role: str):
        return {
            "role": role,
            "content": prompt
        }
    
