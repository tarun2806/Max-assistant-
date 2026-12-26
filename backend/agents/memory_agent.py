import json
import os
import logging
from datetime import datetime
from typing import Dict, Any, Optional
from core.agent_bus import AgentBus
from core.security_vault import SecureMemoryVault

logger = logging.getLogger("MEMORY_AGENT")

class MemoryAgent:
    """
    MAX OS v4.0 Memory Agent (Hybrid Semantic Layout)
    Manages structured long-term facts and identity layers with vector search support.
    """
    def __init__(self, bus: AgentBus, storage_dir: str = "backend/memory"):
        import threading
        from concurrent.futures import ThreadPoolExecutor
        
        self.bus = bus
        self.long_term_path = os.path.join(storage_dir, "long_term.json")
        
        # Concurrency
        self.lock = threading.RLock()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="MemoryWorker")
        
        # 1. Secure Vault (Neural Encryption) - Must be first for decryption
        self.vault = SecureMemoryVault()
        self.sensitive_fields = ["name", "phone_model", "content"]
        
        # 2. Symbolic Memory (The Source of Truth)
        self.long_term = self._load(self.long_term_path)
        
        # 3. Semantic Memory (The Fluid Search Layer)
        from core.semantic_memory import SemanticMemory
        self.semantic = SemanticMemory(storage_dir=os.path.join(storage_dir, "vectors"))
        
        # 4. Short-Term Memory (Rolling Context)
        self.short_term = []
        self.stm_limit = 10  # Configurable turn limit
        
        # Subscribe to events
        self.bus.subscribe("SAVE_MEMORY", lambda p: self.executor.submit(self._save_memory_task, p))
        self.bus.subscribe("RECALL_MEMORY", lambda p: self.executor.submit(self._recall_memory_task, p))
        self.bus.subscribe("STM_UPDATE", self.update_short_term_memory)
        self.bus.subscribe("STM_QUERY", self.get_short_term_memory)
        self.bus.subscribe("GET_MEMORY_SNAPSHOT", self._get_memory_snapshot_task)
        self.bus.subscribe("SYSTEM_BOOT", self._on_boot)

    def _load(self, path: str) -> Dict:
        if os.path.exists(path):
            try:
                with open(path, 'r') as f:
                    data = json.load(f)
                    
                # 🔐 Transparent Decryption
                return self.vault.decrypt_fields(data, self.sensitive_fields)
            except Exception as e:
                logger.error(f"❌ MemoryAgent: Load/Decrypt Error: {e}. Resetting.")
                
        return {
            "identities": {"assistant": {}, "user": {}},
            "memory_layers": {"user_profile": {}, "preferences": {}, "facts": []}
        }

    def _save(self, data: Any, path: str):
        # 🔐 Transparent Encryption (on deep copy)
        import copy
        encrypted_data = self.vault.encrypt_fields(copy.deepcopy(data), self.sensitive_fields)
        
        with open(path, 'w') as f:
            json.dump(encrypted_data, f, indent=4)

    def update_short_term_memory(self, payload: Dict[str, Any]):
        """
        Updates the rolling context window (Short-Term Memory).
        Payload: {role: str, content: str, timestamp: str, res_id: str (optional)}
        """
        role = payload.get("role")
        content = payload.get("content")
        
        # 🗑️ HARD RESET HANDLER
        if content == "CLEAR_CONTEXT_ALL":
            logger.info("🧠 MemoryAgent: Purging all rolling context (STM).")
            self.short_term = []
            return

        timestamp = payload.get("timestamp", datetime.now().isoformat())
        res_id = payload.get("res_id")

        if not role or not content:
            return

        # Deduplication check for the very last message to prevent echoing
        if self.short_term:
            last_msg = self.short_term[-1]
            if last_msg["content"] == content and last_msg["role"] == role:
                return

        message_entry = {
            "role": role,
            "content": content,
            "timestamp": timestamp,
            "res_id": res_id
        }

        self.short_term.append(message_entry)
        
        # Enforce rolling window limit
        if len(self.short_term) > self.stm_limit:
            self.short_term.pop(0)  # Remove oldest

        logger.info(f"🧠 STM Updated: [{role}] {content[:30]}...")

    def get_short_term_memory(self, payload: Dict[str, Any] = None):
        """
        Returns the current short-term memory context.
        """
        req_id = payload.get("request_id") if payload else None
        
        self.bus.emit("STM_CONTEXT", {
            "context": self.short_term,
            "request_id": req_id
        })

    def _validate_and_schema(self, text: str) -> Optional[Dict[str, Any]]:
        """
        Validates and structures raw text into trusted memory schema.
        Returns None if invalid/noise.
        Schema: type, subject, value, confidence, timestamp
        """
        # 1. Noise Filter
        clean_text = text.strip()
        if len(clean_text) < 5: return None
        if clean_text.lower() in ["none", "null", "undefined", "nan", "memory synchronized"]: return None
        
        # 2. Heuristic Categorization
        text_lower = clean_text.lower()
        mem_typ = "fact"
        subject = "general"
        confidence = 0.85 # Base confidence for extracted info

        # Identity patterns
        if "my name is" in text_lower:
            mem_typ = "identity"
            subject = "user"
            confidence = 1.0
        elif "your name is" in text_lower or "you are" in text_lower:
             mem_typ = "identity"
             subject = "assistant"
             confidence = 1.0
        
        # Preference patterns
        elif any(wd in text_lower for wd in ["i like", "i love", "i prefer", "my favorite"]):
             mem_typ = "preference"
             subject = "user"
             confidence = 0.9
             
        # Hardware patterns
        elif any(wd in text_lower for wd in ["battery", "screen", "wifi", "ram", "cpu"]):
             mem_typ = "system"
             subject = "hardware"
        
        return {
            "type": mem_typ,
            "subject": subject,
            "value": clean_text,
            "content": clean_text, # Back-compat
            "confidence": confidence,
            "mentions": 1,
            "source": "inference" if confidence < 1.0 else "user",
            "timestamp": datetime.now().isoformat()
        }

    def _save_memory_task(self, payload: Dict[str, Any]):
        """Background worker for saving memory."""
        # 🛑 DIAGNOSTIC GUARD: Block Memory Writes
        from core.kernel_state import kernel_state, SystemState
        if kernel_state.get_state() == SystemState.DIAGNOSTIC:
            logger.warning("🛡️ Memory Lock: Write attempt blocked in DIAGNOSTIC mode.")
            return

        fact_raw = payload.get("text", "")
        
        # 🛡️ VALIDATION GATE
        validated_entry = self._validate_and_schema(fact_raw)
        if not validated_entry:
            logger.info(f"🗑️ Memory Discarded (Invalid/Noise): '{fact_raw}'")
            return
            
        with self.lock:
            # Ensure structure
            if "identities" not in self.long_term: self.long_term["identities"] = {"assistant": {}, "user": {}}
            if "memory_layers" not in self.long_term: self.long_term["memory_layers"] = {"user_profile": {}, "preferences": {}, "facts": []}

            logger.info(f"🧠 MemoryAgent: Syncing {validated_entry['type'].upper()} -> '{validated_entry['value']}'")
            
            # 💾 PHASE 1: Symbolic Storage (JSOON)
            # Identity Logic
            if validated_entry["type"] == "identity" and validated_entry["subject"] == "user":
                 # Extract name (Simple heuristic)
                 if "my name is" in validated_entry["value"].lower():
                     name = validated_entry["value"].lower().split("my name is")[-1].strip(" .")
                     self.long_term["identities"]["user"]["name"] = name.title()
            
            # ⚡ Intelligent Reinforcement (Mentions & Confidence)
            facts_list = self.long_term["memory_layers"]["facts"]
            existing_fact = None
            for f in facts_list:
                if validated_entry["value"].lower() == f.get("content", "").lower():
                    existing_fact = f
                    break
            
            if existing_fact:
                existing_fact["mentions"] = existing_fact.get("mentions", 1) + 1
                # Boost confidence with repeat mentions (Max 1.0)
                existing_fact["confidence"] = min(1.0, existing_fact.get("confidence", 0.8) + 0.05)
                logger.info(f"♻️ Memory Reinforced: '{validated_entry['value']}' (Mentions: {existing_fact['mentions']}, Confidence: {existing_fact['confidence']})")
                self._save(self.long_term, self.long_term_path)
            else:
                facts_list.append(validated_entry)
                
                # 🧠 PHASE 2: Semantic Storage (Vector)
                self.semantic.add_fact(
                    validated_entry["value"], 
                    metadata={
                        "type": validated_entry["type"], 
                        "subject": validated_entry["subject"],
                        "timestamp": validated_entry["timestamp"]
                    }
                )
                
                self._save(self.long_term, self.long_term_path)
                logger.info("✅ Hybrid Memory Synchronization Complete.")

    def _recall_memory_task(self, payload: Dict[str, Any]):
        """Background worker for semantic recall."""
        query = payload.get("query")
        if not query: return
        
        logger.info(f"🔍 MemoryAgent: Semantic recall for -> '{query}'")
        
        # 1. Semantic Search (Optimized Vector Scan)
        semantic_results = self.semantic.query(query, n_results=3)
        
        validation_pool = set()
        with self.lock:
             # Snapshot current truth for validation
             validation_pool = {f["content"].lower() for f in self.long_term["memory_layers"]["facts"]}

        # 2. Validation against JSON (Source of Truth)
        valid_facts = []
        for result in semantic_results:
            content = result["content"]
            if content.lower() in validation_pool:
                valid_facts.append(content)
        
        # Emit results back to the brain
        self.bus.emit("RECALL_RESULT", {
            "query": query,
            "facts": valid_facts,
            "request_id": payload.get("request_id")
        })

    def _get_memory_snapshot_task(self, payload: Dict[str, Any]):
        """Generates a plain-text context for the LLM."""
        req_id = payload.get("request_id")
        
        with self.lock:
            context_parts = []
            
            # 1. Identity
            ident = self.long_term.get("identities", {})
            user = ident.get("user", {})
            if user.get("name"):
                context_parts.append(f"USER: {user['name']} (Role: {user.get('role', 'Expert')})")
            
            # 2. User Profile (Facts)
            profile = self.long_term.get("memory_layers", {}).get("user_profile", {})
            for k, v in profile.items():
                context_parts.append(f"User Knowledge: {k} is {v}")
                
            # 3. Short Fact list (Last 5)
            facts = self.long_term.get("memory_layers", {}).get("facts", [])
            for f in facts[-5:]:
                content = f.get('content')
                conf = f.get('confidence', 0.8)
                mentions = f.get('mentions', 1)
                
                label = ""
                if conf < 0.9: label = " (Low Confidence)"
                elif conf >= 1.0: label = " (Verfied)"
                
                context_parts.append(f"Recorded Fact: {content}{label} [Seen {mentions}x]")
                
            context_str = "\n".join([f"- {p}" for p in context_parts])
            
            self.bus.emit("MEMORY_SNAPSHOT_RESULT", {
                "context": context_str,
                "request_id": req_id
            })

    def _on_boot(self, payload: Dict[str, Any]):
        logger.info("🧠 Memory Agent: Neural patterns loaded.")

    def heartbeat(self):
        self.bus.emit("AGENT_HEARTBEAT", {"agent": "memory_agent"})
