# Guide Portal

Portal est le workspace en libre-service destiné aux personnes qui travaillent
avec des **espaces de stockage**, des fichiers, des collaborateurs, le suivi de
l'utilisation et les demandes liées à leur projet, sans avoir à connaître
l'administration du stockage.

## Pour commencer

1. Ouvrez `/portal` et sélectionnez le projet auquel vous avez accès.
2. Ouvrez ou créez un [espace de stockage](spaces/index.md), selon votre rôle.
3. Utilisez [Fichiers](files/index.md) pour parcourir, importer, télécharger,
   prévisualiser et restaurer des fichiers.
4. Consultez [Collaboration](collaboration.md) pour comprendre les accès et le partage.
5. Consultez [État du stockage](storage-health.md) pour suivre la capacité disponible
   et les alertes.
6. Utilisez [Demandes](help-requests.md) lorsqu'un administrateur doit modifier
   les membres du projet, une limite de stockage ou un paramètre non délégué.

Le tableau de bord affiche **Transfert** lorsque le point de terminaison du projet
fournit les journaux d'usage Ceph. Un relevé sans trafic affiche **0 B**.
Si le relevé échoue, la carte reste visible sans valeur.

## Rôles

- **Portal User** travaille avec les espaces qui lui sont accessibles et peut
  agir sur leur contenu selon son rôle dans chaque espace.
- **Portal Manager** possède des responsabilités supplémentaires dans le projet
  Portal, décrites dans ce guide.

Portal Manager est un rôle Portal. Il est indépendant du workspace Manager et
ne donne pas accès à `/manager`.

## Outils externes

Lorsqu'ils sont activés, les [outils externes](external-tools.md) permettent de
créer des identifiants pour un client S3. Cette page présente uniquement les
informations d'endpoint et d'identification utiles à l'utilisateur ; la gestion
des identifiants de la plateforme reste du ressort de l'administrateur.
