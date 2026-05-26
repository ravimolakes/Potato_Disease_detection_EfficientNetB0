from fastapi import FastAPI, File, UploadFile, HTTPException
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pathlib import Path
import numpy as np
from PIL import Image
from io import BytesIO
import tensorflow as tf
import logging
from tensorflow.keras.applications.efficientnet import preprocess_input

BASE_DIR = Path(__file__).resolve().parent.parent
SAVED_MODELS_DIR = BASE_DIR / "saved_models"


def resolve_model_path(*candidates: str) -> Path:
    for candidate in candidates:
        path = SAVED_MODELS_DIR / candidate
        if path.exists():
            return path
    raise FileNotFoundError(
        f"Model not found. Checked: {[str(SAVED_MODELS_DIR / c) for c in candidates]}"
    )


logger = logging.getLogger("uvicorn.error")


app = FastAPI()


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


try:
    disease_model_path = resolve_model_path("1/best_potato_model.h5")
    leaf_detector_path = resolve_model_path("potato_leaf_detector_old.h5")
    DISEASE_MODEL = tf.keras.models.load_model(disease_model_path, compile=False)
    LEAF_DETECTOR = tf.keras.models.load_model(leaf_detector_path, compile=False)
except Exception as e:
    logger.error(f"Error loading models: {str(e)}")
    raise RuntimeError("Error loading models")

LEAF_DETECTOR.compile(
    optimizer='adam',
    loss='categorical_crossentropy',
    metrics=['accuracy']
)


CLASS_NAMES = ["Early Blight", "Late Blight", "Healthy"]


# Minimum probability from the leaf detector to accept the image as a potato leaf.
# Lowered from 0.5 so that heavily diseased leaves (which look less "green") still pass.
LEAF_THRESHOLD = 0.10

# Minimum disease model confidence required to override a low leaf-detector score.
# If the leaf detector score is below LEAF_THRESHOLD but the disease model is very
# confident, we still accept (handles edge cases like severe early blight).
DISEASE_OVERRIDE_THRESHOLD = 0.90

def read_file_as_image(data: bytes) -> np.ndarray:
    
    try:
        image = Image.open(BytesIO(data)).convert("RGB").resize((224, 224))  
        image = np.array(image)
        image = preprocess_input(image)  
        return image
    except Exception as e:
        logger.error(f"Error reading the uploaded image: {str(e)}")
        raise HTTPException(status_code=400, detail="Error reading the uploaded image")

@app.post("/predict")
async def predict(file: UploadFile = File(...)):
   
    logger.info(f"Received file: {file.filename}")
    if not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="Invalid file type. Please upload an image.")

    try:
        
        contents = await file.read()
        image = read_file_as_image(contents)
        img_batch = np.expand_dims(image, 0)  # Add batch dimension

        # Step 1: leaf gate — is this a potato leaf?
        leaf_predictions = LEAF_DETECTOR.predict(img_batch)
        potato_leaf_probability = float(leaf_predictions[0][1])
        logger.info(f"Leaf predictions for {file.filename}: {leaf_predictions} (potato_prob={potato_leaf_probability:.3f})")

        # Step 2: disease classification
        disease_predictions = DISEASE_MODEL.predict(img_batch)
        predicted_class = CLASS_NAMES[np.argmax(disease_predictions[0])]
        confidence = float(np.max(disease_predictions[0]))
        logger.info(f"Disease predictions: {predicted_class} ({confidence:.3f})")

        # Reject if leaf detector is not convinced AND disease model is not overwhelmingly sure.
        # This lets diseased leaves (low leaf score) through when disease confidence is very high,
        # while blocking random non-leaf images that happen to score moderately on both.
        if potato_leaf_probability < LEAF_THRESHOLD and confidence < DISEASE_OVERRIDE_THRESHOLD:
            return JSONResponse(
                status_code=400,
                content={"error": "The uploaded image does not appear to be a potato leaf. Please upload a valid potato leaf image."},
            )

        return {
            "class": predicted_class,
            "confidence": confidence,
            "message": "Prediction successful",
        }

    except Exception as e:
        logger.error(f"Error occurred during prediction: {str(e)}")
        raise HTTPException(status_code=500, detail=f"An error occurred during prediction: {str(e)}")

@app.get("/")
def root():
    
    return {"message": "Potato Leaf Disease Detection API is running."}
