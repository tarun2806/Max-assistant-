
import Quartz
import Vision
from Cocoa import NSURL, NSDictionary
from Foundation import NSArray
import logging

def perform_ocr(image_path):
    input_url = NSURL.fileURLWithPath_(image_path)
    
    # Create request handler
    request_handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(input_url, None)
    
    # Create OCR request
    results = []
    
    def completion_handler(request, error):
        if error:
            print(f"OCR Error: {error}")
            return
        
        observations = request.results()
        for observation in observations:
            # observation is a VNRecognizedTextObservation
            top_candidates = observation.topRecognizedStrings_(1)
            if top_candidates:
                results.append(top_candidates[0])

    request = Vision.VNRecognizeTextRequest.alloc().initWithCompletionHandler_(completion_handler)
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    
    # Perform request
    success, error = request_handler.performRequests_error_([request], None)
    
    if not success:
        print(f"Failed to perform OCR: {error}")
        return ""
    
    return "\n".join(results)

if __name__ == "__main__":
    # Test with a dummy path or just check if imports work
    print("Vision framework loaded successfully")
