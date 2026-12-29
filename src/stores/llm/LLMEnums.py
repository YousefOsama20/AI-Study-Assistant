from enum import Enum

class LLMEnums(Enum):

    OPENAI = "OPENAI"
    OPENROUTER = "OPENROUTER"
    COHERE = "COHERE"
    GEMINI = "GEMINI"
 

class OpenAIEnums(Enum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"

class CohereEnums(Enum):
    SYSTEM = "SYSTEM"
    USER = "USER"
    ASSISTANT = "CHATBOT" 

    # Embed
    QUERY = "search_query"
    DOCUMENT = "search_document"
    
class GeminiEnums(Enum):
    MODEL = "model"
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"

class DocumentTypeEnum(Enum):
    DOCUMENT = "document"
    QUERY = "query"
