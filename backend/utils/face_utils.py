import cv2
import numpy as np
import base64
import os
import glob

# Get absolute path for biometric data
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRAINING_DIR = os.path.join(BASE_DIR, "data", "training")
IDENTITY_FILE = os.path.join(BASE_DIR, "data", "owner_vector.npy")

face_cascade = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')

def decode_base64_image(base64_string):
    try:
        if "," in base64_string:
            header, encoded = base64_string.split(",", 1)
        else:
            encoded = base64_string
        data = base64.b64decode(encoded)
        nparr = np.frombuffer(data, np.uint8)
        return cv2.imdecode(nparr, cv2.IMREAD_COLOR)
    except Exception:
        return None

def extract_face_signature(frame):
    """
    Improved Feature Signature.
    Uses better contrast handling and a higher-resolution feature grid.
    """
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    
    # Adaptive Histogram Equalization for better details in shadows
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8,8))
    gray = clahe.apply(gray)
    
    faces = face_cascade.detectMultiScale(gray, 1.1, 5)

    if len(faces) == 0:
        return None, "SEARCHING..."

    x, y, w, h = faces[0]
    face_roi = gray[y:y+h, x:x+w]
    face_roi = cv2.resize(face_roi, (160, 160))
    
    # Feature extraction (Grid Mean)
    # We use a 16x16 grid for higher fidelity (256 dimensions)
    grid_size = 16
    features = []
    for i in range(grid_size):
        for j in range(grid_size):
            cell = face_roi[i*10: (i+1)*10, j*10: (j+1)*10]
            features.append(np.mean(cell))
    
    vector = np.array(features, dtype=np.float32)
    # Mean-center and Normalize
    vector = vector - np.mean(vector)
    vector = vector / (np.linalg.norm(vector) + 1e-6)
    return vector, None

def enroll_face_batch(image_list):
    """
    Takes a batch of 10-80 images and creates a robust Identity Signature Cluster.
    """
    vectors = []
    for img_str in image_list:
        frame = decode_base64_image(img_str)
        if frame is not None:
            vector, err = extract_face_signature(frame)
            if vector is not None:
                vectors.append(vector)
    
    if len(vectors) < 10:
        return False, f"Biolock Failure: Only {len(vectors)} samples captured. Keep face in center."

    os.makedirs(os.path.dirname(IDENTITY_FILE), exist_ok=True)
    np.save(IDENTITY_FILE, np.array(vectors))
    return True, f"Secured Identity with {len(vectors)} biometric samples."

def verify_face_biometrics(image_str, threshold=0.35): # LOOSENED THRESHOLD
    """
    Industry Standard Distance-Based Matching.
    """
    frame = decode_base64_image(image_str)
    if frame is None:
        return False, "OP_ERR: BLUR", 0

    if not os.path.exists(IDENTITY_FILE):
        return True, "needs_enrollment", 0

    current_vector, err = extract_face_signature(frame)
    if current_vector is None:
        return False, err or "SCANNING...", 0

    # Load stored identity cluster
    owner_vectors = np.load(IDENTITY_FILE)
    
    # Calculate Euclidean distances to all samples
    distances = [np.linalg.norm(current_vector - owner_vector) for owner_vector in owner_vectors]
    min_dist = min(distances)
    
    # Confidence calculation (normalized for 0-1 range)
    # Closer to 0 means better match.
    confidence = max(0, 1 - (min_dist))

    # DEBUG: Return the distance in the message for calibration
    if min_dist < threshold:
        return True, f"VERIFIED (δ:{round(min_dist, 2)})", round(float(confidence), 2)
    
    return False, f"MISMATCH (δ:{round(min_dist, 2)})", round(float(confidence), 2)
