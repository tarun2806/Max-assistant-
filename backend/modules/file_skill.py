import os
import subprocess
import glob
import logging
from typing import List, Dict, Any
from .base import Skill

logger = logging.getLogger("FILE_SKILL")

class FileSkill(Skill):
    """
    MAX OS FILE AGENT
    -----------------
    Handles filesystem operations including searching, opening, and creating files.
    """
    
    def __init__(self, pref_manager=None):
        self.pref_manager = pref_manager

    @property
    def skill_name(self) -> str:
        return "file_system"

    @property
    def description(self) -> str:
        return "Manage files and folders (search, open, create, list)."

    @property
    def entities(self) -> List[str]:
        return ["file_name", "query", "target_dir", "content"]

    @property
    def intents(self) -> List[str]:
        return ["find_file", "open_file", "create_file", "list_directory"]

    async def handle(self, intent: str, entities: Dict[str, Any], context: Dict[str, Any]) -> str:
        if intent == "find_file":
            return await self._smart_find(entities.get("query") or entities.get("file_name"))

        elif intent == "open_file":
            raw_text = entities.get("raw_text", "").lower()
            file_name = entities.get("file_name") or entities.get("query")
            
            # Refine query if raw_text is available
            if not file_name and raw_text:
                file_name = raw_text.replace("open", "").strip()
            
            if not file_name: return "Which file do you want me to open?"
            
            # Detect intents
            reveal_in_finder = "in finder" in raw_text or "in finder" in file_name
            is_folder_request = "folder" in raw_text or "folder" in file_name
            
            # Clean up cleanup query
            clean_query = file_name.replace("in finder", "").replace("folder", "").strip()
            if not clean_query: clean_query = file_name # fallback
            
            # 1. Check Learning Memory
            found_path = None
            if self.pref_manager:
                found_path = self.pref_manager.get_file_mapping(clean_query)

            # 2. Smart Search (mdfind)
            if not found_path:
                found_path = await self._find_best_match(clean_query, is_folder=is_folder_request)
            
            if not found_path:
                return f"I searched everywhere but couldn't find '{clean_query}'."
            
            # 3. Open Logic
            try:
                cmd = ["open", "-R", found_path] if reveal_in_finder else ["open", found_path]
                subprocess.run(cmd, check=True)
                
                # 4. Learn for next time
                if self.pref_manager:
                    self.pref_manager.learn_file_mapping(clean_query, found_path)
                
                action_desc = "Revealing" if reveal_in_finder else "Opening"
                return f"{action_desc} {os.path.basename(found_path)}."
            except Exception as e:
                return f"Error opening file: {e}"

        elif intent == "create_file":
            name = entities.get("name") or entities.get("file_name")
            file_type = entities.get("type", "text").lower()
            content = entities.get("content", "")
            target_dir = entities.get("target_dir")
            
            if not name: 
                name = "untitled"

            # ---------------------------------------------------------
            # 🌍 UNIVERSAL FILE TYPE SUPPORT (Layer 4 Upgrade)
            # ---------------------------------------------------------
            extension_map = {
                # Documents
                "excel": ".csv", "sheet": ".csv", "spreadsheet": ".csv", "csv": ".csv",
                "word": ".txt", "doc": ".txt", "document": ".txt", "text": ".txt", "txt": ".txt", 
                "pdf": ".pdf", "markdown": ".md", "md": ".md", 
                "presentation": ".pptx", "powerpoint": ".pptx",
                # Images
                "image": ".png", "photo": ".png", "picture": ".png", 
                "png": ".png", "jpg": ".jpg", "jpeg": ".jpg", "svg": ".svg", "gif": ".gif",
                # Code
                "python": ".py", "javascript": ".js", "js": ".js", "html": ".html", "css": ".css",
                "json": ".json", "yaml": ".yaml", "xml": ".xml", "java": ".java", "c": ".c", "cpp": ".cpp",
                # System / Archives
                "dmg": ".dmg", "zip": ".zip", "tar": ".tar", "iso": ".iso",
                # Audio / Video
                "mp3": ".mp3", "wav": ".wav", "mp4": ".mp4", "mov": ".mov"
            }
            
            # 1. Determine Extension
            # If user said "create logo.png", rely on name.
            # If user said "create logo" and type "image", append ".png".
            ext_found = any(name.endswith(ext) for ext in set(extension_map.values()))
            
            if not ext_found:
                # Find best match in map
                matched_ext = ".txt" # Default
                for key, ext in extension_map.items():
                    if key in file_type or key in name.lower():
                        matched_ext = ext
                        break
                name += matched_ext
                
            # 2. Determine Location
            base_dir = os.path.expanduser("~/Documents")
            
            if target_dir:
                td = target_dir.lower()
                
                # Check known aliases
                if "desktop" in td:
                    base_dir = os.path.expanduser("~/Desktop")
                elif "downloads" in td or "download" in td:
                    base_dir = os.path.expanduser("~/Downloads")
                elif "documents" in td:
                    base_dir = os.path.expanduser("~/Documents")
                
                # Check explicit paths
                elif target_dir.startswith("/") or target_dir.startswith("~"):
                    expanded = os.path.expanduser(target_dir)
                    if os.path.isdir(expanded):
                        base_dir = expanded
                    elif os.path.isdir(os.path.dirname(expanded)):
                        # If user gave a full file path by mistake, take dirname
                        base_dir = os.path.dirname(expanded)
                        
                # Smart Directory Search (The magic)
                else:
                    # Look for a folder matching the name
                    # e.g. "in my project" captures "my project"
                    clean_target = target_dir.replace("folder", "").replace("directory", "").strip()
                    logger.info(f"🔍 Searching for storage location: {clean_target}")
                    
                    # Reuse our smart finder
                    found_dir = await self._find_best_match(clean_target, is_folder=True)
                    if found_dir:
                        base_dir = found_dir
                        logger.info(f"✅ Resolved location '{target_dir}' -> '{base_dir}'")
            
            try:
                path = os.path.join(base_dir, name)
                
                # Check uniqueness
                counter = 1
                original_path = path
                while os.path.exists(path):
                    root, ext = os.path.splitext(original_path)
                    path = f"{root}_{counter}{ext}"
                    counter += 1

                # Create the file
                # For non-text binary types (images, pdfs), we just touch the file to avoid corruption
                # For basic text types, we write content/dummy data
                is_binary = name.endswith((".png", ".jpg", ".jpeg", ".pdf", ".dmg", ".zip", ".iso", ".mp3", ".mp4", ".mov"))
                
                if is_binary:
                    # Create empty binary file
                    with open(path, "wb") as f:
                        pass
                else:
                    # Text-based creation
                    if not content:
                        if name.endswith(".csv"):
                            content = "ID,Name,Value\n1,Test,100"
                        elif name.endswith(".html"):
                            content = "<html><body><h1>New File</h1></body></html>"
                        elif name.endswith(".py"):
                            content = "# New Python Script\nprint('Hello World')\n"
                        elif name.endswith(".js"):
                            content = "// New JS Script\nconsole.log('Hello World');\n"
                            
                    with open(path, "w") as f:
                        f.write(content)
                    
                return f"Created {name} in {os.path.basename(base_dir)}"
            except Exception as e:
                return f"Failed to create file: {e}"

        elif intent == "list_directory":
            target = entities.get("target_dir") or os.getcwd()
            try:
                items = os.listdir(target)
                files = [i for i in items if os.path.isfile(os.path.join(target, i))]
                dirs = [i for i in items if os.path.isdir(os.path.join(target, i))]
                return f"In {os.path.basename(target)}: {len(dirs)} folders, {len(files)} files."
            except Exception as e:
                return f"Error listing directory: {e}"

        return "File system operation not recognized."

    async def _smart_find(self, query: str) -> str:
        if not query: return "What file should I look for?"
        
        try:
            cmd = ["mdfind", f"kMDItemDisplayName == '*{query}*'c"]
            result = subprocess.run(cmd, capture_output=True, text=True)
            matches = [p for p in result.stdout.splitlines() if p.strip()]
            
            clean_matches = [m for m in matches if "/Library/" not in m and "/." not in m]
            
            if not clean_matches:
                return f"No files found matching '{query}'."
                
            return "Found matches:\n" + "\n".join([f"- {os.path.basename(m)}" for m in clean_matches[:5]])
        except Exception as e:
            return f"Search failed: {e}"

    async def _find_best_match(self, query: str, is_folder: bool = False) -> str:
        """Find the single best matching file"""
        # Exact path check
        if os.path.exists(query):
            return query
            
        # Spotlight Search (mdfind)
        try:
            # Search for name match
            # If looking for folder, add kind:folder
            search_query = f"kMDItemDisplayName == '*{query}*'c"
            if is_folder:
                 search_query += " && kMDItemKind == 'Folder'"
            
            cmd = ["mdfind", search_query]
            result = subprocess.run(cmd, capture_output=True, text=True)
            matches = [p for p in result.stdout.splitlines() if p.strip()]
            
            # Filter junk
            clean_matches = [m for m in matches if "/Library/" not in m and "/." not in m]
            
            if clean_matches:
                # Prioritize Documents/Desktop
                priority = [m for m in clean_matches if "Documents" in m or "Desktop" in m]
                if priority:
                    return priority[0]
                return clean_matches[0]
        except:
            pass
        return None
