import os
from ultralytics import YOLO


class ChessVision:
    def __init__(self, model_path="models/yolo_chess.pt"):
        self.model_path = model_path
        self.model = None
        self.load_model()

    def load_model(self):
        """Charge le modèle s'il existe dans le dossier models."""
        if os.path.exists(self.model_path) and os.path.getsize(self.model_path) > 0:
            try:
                self.model = YOLO(self.model_path)
            except:
                self.model = None

    def save_label(self, img_path, grid):
        """Enregistre les positions pour l'entraînement de l'IA (format YOLO)."""
        if not img_path: return
        os.makedirs("training_data/labels", exist_ok=True)
        label_path = img_path.replace("images", "labels").replace(".png", ".txt")

        mapping = {
            'P': 0, 'N': 1, 'B': 2, 'R': 3, 'Q': 4, 'K': 5,
            'p': 6, 'n': 7, 'b': 8, 'r': 9, 'q': 10, 'k': 11
        }

        with open(label_path, "w", encoding="utf-8") as f:
            for r in range(8):
                for c in range(8):
                    piece = grid[r][c].piece
                    if piece in mapping:
                        x_center = (c + 0.5) / 8
                        y_center = (r + 0.5) / 8
                        f.write(f"{mapping[piece]} {x_center:.6f} {y_center:.6f} 0.125 0.125\n")