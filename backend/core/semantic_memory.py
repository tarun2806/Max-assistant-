import os
import logging
from typing import List, Dict, Any, Optional

from core.security_vault import SecureMemoryVault

logger = logging.getLogger("SEMANTIC_MEMORY")

class SemanticMemory:
    """
    MAX OS v4.0 Semantic Memory Layer
    Wraps ChromaDB for local vector embeddings and similarity search.
    """
    def __init__(self, storage_dir: str = "backend/memory/vectors"):
        self.storage_dir = storage_dir
        self.collection_name = "max_facts"
        self.client = None
        self.collection = None
        self.enabled = False
        
        # 3. Secure Vault (Neural Encryption)
        self.vault = SecureMemoryVault()
        
        try:
            import chromadb
            from chromadb.config import Settings
            
            # Initialize local Chroma client
            self.client = chromadb.PersistentClient(path=self.storage_dir)
            
            # Create or get collection
            # By default, Chroma uses Sentence Transformers (all-MiniLM-L6-v2) 
            # which is lightweight and local.
            self.collection = self.client.get_or_create_collection(
                name=self.collection_name,
                metadata={"hnsw:space": "cosine"}
            )
            self.enabled = True
            logger.info("🧠 SemanticMemory: ChromaDB vector index initialized.")
        except Exception as e:
            logger.error(f"❌ SemanticMemory: Failed to initialize: {e}")
            logger.warning("⚠️ SemanticMemory: Falling back to symbolic-only memory.")

    def add_fact(self, fact: str, metadata: Optional[Dict] = None):
        """Vectorize and store a new fact."""
        if not self.enabled: return
        
        try:
            import uuid
            # Store plaintext for semantic indexing
            # Security Note: Vector DB is treated as an ephemeral index. 
            # Real persistence/security is handled by MemoryAgent's encrypted JSON.
            
            self.collection.add(
                documents=[fact],
                ids=[str(uuid.uuid4())],
                metadatas=[metadata or {}]
            )
            logger.info(f"💾 SemanticMemory: Fact vectorized -> '{fact[:20]}...'")
        except Exception as e:
            logger.error(f"❌ SemanticMemory: Add failed: {e}")

    def query(self, text: str, n_results: int = 3) -> List[Dict[str, Any]]:
        """Semantic search for similar facts."""
        if not self.enabled: return []
        
        try:
            results = self.collection.query(
                query_texts=[text],
                n_results=n_results
            )
            
            formatted_results = []
            if results["documents"]:
                for i in range(len(results["documents"][0])):
                    content = results["documents"][0][i]
                    
                    formatted_results.append({
                        "content": content,
                        "metadata": results["metadatas"][0][i],
                        "distance": results["distances"][0][i]
                    })
            return formatted_results
        except Exception as e:
            logger.error(f"❌ SemanticMemory: Query failed: {e}")
            return []

    def clear(self):
        """Nuclear option: Reset vector index."""
        if not self.enabled: return
        try:
            self.client.delete_collection(self.collection_name)
            self.collection = self.client.get_or_create_collection(name=self.collection_name)
            logger.warning("🗑️ SemanticMemory: Vector collection reset.")
        except Exception as e:
            logger.error(f"❌ SemanticMemory: Reset failed: {e}")
