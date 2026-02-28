from ultralytics import YOLO
import os
import torch


def lancer_entrainement():
    # 1. Vérification des données
    img_dir = "training_data/images"
    if not os.path.exists(img_dir):
        print("❌ Erreur : Dossier 'training_data/images' introuvable.")
        return

    nb_images = len([f for f in os.listdir(img_dir) if f.endswith('.png')])
    print(f"📦 Données détectées : {nb_images} images.")

    if nb_images < 20:
        print("⚠️ Pas assez d'images pour un bon résultat (minimum 20).")
        return

    # 2. Choix du matériel (GPU NVIDIA ou CPU)
    device = "0" if torch.cuda.is_available() else "cpu"
    print(f"⚙️ Entraînement sur : {device.upper()}")

    # 3. Chargement du modèle de base
    model = YOLO("yolov8n.pt")

    # 4. Lancement de l'apprentissage
    # On fait 50 passes (epochs) pour que l'IA mémorise bien les pièces
    model.train(
        data="chess_data.yaml",
        epochs=50,
        imgsz=640,
        device=device,
        project="runs/detect",
        name="chess_model"
    )

    # 5. Exportation vers ton dossier models
    path_resultat = "runs/detect/chess_model/weights/best.pt"
    if os.path.exists(path_resultat):
        os.makedirs("models", exist_ok=True)
        # On le renomme pour que main.py le reconnaisse
        import shutil
        shutil.copy(path_resultat, "models/yolo_chess.pt")
        print("✨ SUCCÈS : Ton IA est prête dans 'models/yolo_chess.pt'")
    else:
        print("❌ L'entraînement a fini mais le fichier final est introuvable.")


if __name__ == "__main__":
    lancer_entrainement()