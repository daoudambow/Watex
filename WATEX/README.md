# WATEX — West Africa Telecom Exchange

Prototype de plateforme B2B de mise en relation et de demandes de cotation pour le matériel Réseaux & Télécoms en Afrique de l'Ouest.

## Fonctionnalités incluses
- Page d'accueil présentant WATEX et ses catégories.
- Catalogue filtrable par catégorie avec produits de démonstration.
- Formulaire « Demander un devis ».
- Enregistrement local des demandes dans une base SQLite.
- Page de présentation, design responsive et logo fourni intégré.

## Lancer le projet sous Windows
1. Décompressez `WATEX_projet_complet.zip`.
2. Ouvrez le dossier `WATEX` dans Visual Studio Code.
3. Ouvrez le terminal intégré (`Terminal` > `Nouveau terminal`).
4. Créez un environnement virtuel :

   ```powershell
   py -m venv .venv
   ```

5. Activez-le :

   ```powershell
   .venv\Scripts\Activate.ps1
   ```

   Si PowerShell bloque l'activation, utilisez temporairement :
   `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`

6. Installez les dépendances :

   ```powershell
   py -m pip install -r requirements.txt
   ```

7. Démarrez le site :

   ```powershell
   py app.py
   ```

8. Ouvrez dans votre navigateur : http://127.0.0.1:5000

## Où retrouver les demandes ?
Les demandes sont stockées dans `instance/watex.sqlite`. Pour les consulter, utilisez un navigateur SQLite (par exemple DB Browser for SQLite) ou un outil SQLite dans VS Code.

## Personnaliser le catalogue
Les produits de démonstration sont créés automatiquement au premier lancement dans `database.py`. Modifiez la liste `demo` pour adapter les produits et catégories.

## Important avant une mise en ligne
Ce projet est un prototype local, pas encore une marketplace prête pour la production. Avant de recevoir de vrais clients ou paiements, il faudra notamment :
- créer un espace administrateur sécurisé pour consulter et traiter les demandes ;
- configurer une vraie clé secrète et les paramètres de production ;
- ajouter protection anti-spam, validation renforcée et politique de confidentialité ;
- vérifier les fournisseurs, les prix, les stocks, les garanties et les délais ;
- ajouter un hébergement HTTPS, sauvegardes et éventuellement un système de paiement sécurisé.

Aucun fournisseur, prix, stock ou délai n'est garanti par les données de démonstration.
