# Règles de développement (Style ECC) — Projet WATEX

## 1. Workflow & Planification
- Avant toute modification importante, propose toujours un plan clair étape par étape et attends validation si l'impact est large.
- Privilégie les modifications ciblées et propres plutôt que de réécrire des fichiers entiers inutilement.

## 2. Sécurité (Prioritaire)
- Ne jamais coder en dur des clés API, mots de passe, tokens ou secrets dans le code Python ou HTML (utiliser des variables d'environnement `.env`).
- Valider et nettoyer toutes les entrées utilisateur côté serveur (formulaires de devis, authentification, recherche) pour éviter les injections SQL et failles XSS.
- Vérifier les permissions sur toutes les routes d'administration (`admin`, `admin_dashboard`).

## 3. Qualité du Code (Python & Templates HTML)
- Respecter la structure du projet (`WATEX/`, `static/`, `templates/`).
- Garder les fonctions courtes, lisibles et avec une gestion d'erreurs explicite (`try/except` ciblés, codes HTTP adaptés).
- Vérifier qu'aucun lien statique ou variable Jinja2 n'est cassé dans les templates HTML.

## 4. Vérification avant validation
- Après chaque modification, vérifier la syntaxe, les imports et proposer un test rapide pour confirmer que l'application démarre sans erreur.