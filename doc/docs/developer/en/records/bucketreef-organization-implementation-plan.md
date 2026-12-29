# BucketReef — Organizations & Delegated Storage Administration

## Plan d’implémentation incrémental pour Codex

**Statut :** proposition de plan de travail, à confronter à la branche réelle du dépôt avant toute implémentation.

**Objectif :** permettre à un fournisseur S3 de déléguer l’administration de ressources RGW à une entité indépendante, dans une enveloppe de stockage contrôlée, sans refonte des workspaces, des autorisations ou du provisioning existants. Préparer l’extension ultérieure vers des allocations fournies par une autre instance BucketReef.

Chaque lot doit être réalisable et testable indépendamment, puis intégré seulement après validation du lot précédent. Les noms de services, tables, champs, routes et feature flags mentionnés sont indicatifs : utiliser les conventions réellement présentes dans le dépôt. Ne pas développer des lots ultérieurs par anticipation.

---

## 1. Contrat fonctionnel à préserver

### 1.1. Modèle métier

| Entité | Règle retenue |
|---|---|
| `Organization` | Périmètre administratif indépendant ; ne correspond pas nécessairement à un tenant Ceph RGW. |
| UI User | Rattachement facultatif à **une seule** organisation. Un utilisateur sans organisation reste une identité globale. |
| UI Group | Rattachement facultatif à une seule organisation ; groupe organisationnel composé uniquement d’utilisateurs du même périmètre. |
| Organization administrator | Autorisation sur une organisation, donnée à un UI User ou UI Group selon les mécanismes existants ; pas un nouveau rôle global. |
| `StorageAllocation` | Enveloppe de capacité accordée par l’administrateur global à une organisation, pour un périmètre de stockage identifié. |
| RGW Account | Rattachement facultatif à une seule allocation. |
| RGW User autonome | Rattachement facultatif à une seule allocation. |
| IAM User d’un RGW Account | Reste géré dans le compte ; pas de rattachement ni de comptabilisation supplémentaire au niveau de l’organisation. |
| S3 Connections et autres contextes génériques | Ne deviennent pas des ressources allouables dans le MVP. |

Une organisation peut disposer de plusieurs allocations, notamment sur différents backends. Le lien d’appartenance d’un RGW Account/User à l’organisation est déduit de son allocation : ne pas maintenir deux sources de vérité. Les ressources et identités sans rattachement restent dans leur périmètre global existant.

Modèle indicatif :

```text
Organization
├── UI Users (0..N ; un user appartient à 0..1 org.)
├── UI Groups (0..N ; un group appartient à 0..1 org.)
├── Organization admin grants (directs / groupes)
└── StorageAllocations (0..N)
    └── Storage scope (backend local ; distant ultérieurement)
        ├── RGW Accounts (0..N)
        └── Standalone RGW Users (0..N)
```

Un périmètre de stockage doit être une identité logique stable, et pas nécessairement une URL d’endpoint : plusieurs endpoints Ceph multisite ou alias peuvent désigner les mêmes ressources. Éviter les doublons d’identité RGW (endpoint/périmètre canonique, tenant, Account ID ou UID suivant le type). Le périmètre d’une allocation est matérialisé à sa création (`scope_kind` + `scope_key`) : une zone autonome pour un endpoint standalone, le realm pour un endpoint multisite entièrement qualifié (realm + zonegroup + zone déclarés ensemble). Une organisation ne détient qu’une allocation par périmètre, y compris à travers plusieurs zones d’un même realm ; l’endpoint référencé reste le endpoint canonique pour les opérations RGW, l’usage et les coûts. L’élargissement multisite est accompagné du scénario de qualification `tests_ceph_functional/test_multisite_allocation_flow.py`, à exécuter sur un lab RGW multisite avant toute extension au-delà des releases qualifiées.

### 1.2. Autorisation et isolation

- Conserver les rôles globaux existants (`ui_none`, `ui_user`, `ui_admin`, `ui_superadmin`) et leurs contrats. `organization_administrator` est une autorisation contextualisée, pas un rôle global.
- Un membre d’une organisation ne peut administrer que son périmètre. Un administrateur d’organisation peut gérer ses utilisateurs, groupes, ressources RGW et la répartition des quotas, dans les limites fixées par le fournisseur.
- Un utilisateur global (sans organisation) peut recevoir, de la part de l’administration globale, des autorisations spécifiques sur une ou plusieurs organisations. Un administrateur délégué ne peut pas gérer les identités globales de ces intervenants.
- Par défaut, interdiction des associations UI inter-organisations et des associations d’un membre d’organisation à des ressources globales. Toute exception éventuelle impliquant des identités globales doit être explicite, accordée par l’administration globale et auditée. Ne pas autoriser les membres d’une organisation A à administrer B implicitement.
- Les groupes globaux et organisationnels ne doivent pas fournir un chemin indirect contournant ces restrictions (proposition MVP : pas de membership croisé ; un groupe global ne contient que des utilisateurs globaux). Les groupes existants sans organisation conservent leurs liens tant que leurs membres restent globaux.
- Les droits directs et hérités restent cumulatifs dans le périmètre autorisé. L’appartenance à une organisation ne donne pas en elle-même accès au Manager, Portal, Browser ni aux données ; un Organization Admin peut s’attribuer des droits qu’il est autorisé à déléguer, ce qui doit être assumé et audité.
- Les interdictions globales et les limites fournisseur ne sont jamais neutralisées par une délégation. Conserver les contrôles de capacité endpoint et d’identité d’exécution existants.
- Pas d’accès délégué à la configuration globale, aux secrets des endpoints, à Ceph Admin, Storage Ops global, aux autres organisations, ni à la promotion vers `ui_admin`/`ui_superadmin`.
- Ne pas utiliser une association dans la base comme preuve d’autorisation sans utiliser le service de résolution des droits et le contrôle de périmètre. Le filtrage frontend ne constitue pas un contrôle de sécurité.
- Les opérations IAM/S3 directes restent soumises aux règles du backend. La frontière Organization vise le plan de contrôle BucketReef : elle ne remplace pas l’isolation native de Ceph ni les policies S3. Ne pas promettre que des credentials S3 fournis hors BucketReef seront automatiquement révoqués.

**Points à valider au lot 0 :** création/invitation et désactivation des UI Users propres à une organisation, mapping OIDC/LDAP et JIT, traitement des groupes globaux, politique des connexions S3 privées et du login S3, périmètre des partages existants et des fonctions inter-contextes. Proposition initiale : empêcher les administrateurs délégués d’accorder des contextes globaux ou d’ouvrir de nouveaux chemins d’accès ; conserver les fonctionnalités non organisationnelles pour les utilisateurs globaux, et désactiver par défaut les contextes non couverts pour les nouveaux membres lorsque leur portée ne peut être démontrée. Une connexion privée personnelle éventuellement autorisée par le fournisseur n’est ni une allocation ni un accès administratif. Ne pas modifier silencieusement les accès hérités lors d’un rattachement.

### 1.3. Capacité et quotas

MVP : enveloppe en octets, présentée dans une unité cohérente avec l’UI existante et convertie selon les unités réelles de RGW. Une enveloppe agrégée en nombre d’objets pourra être ajoutée si nécessaire, sans présumer qu’elle existe déjà. Les limites individuelles existantes en nombre d’objets sont conservées.

```text
Allocation : 200 TiB
  RGW Account Production : 80 TiB
  RGW Account Backup     : 50 TiB
  RGW Account Research   : 30 TiB
  RGW User Legacy        : 10 TiB
  Non attribué           : 30 TiB
```

- `allocated` = plafond accordé à l’organisation ; `assigned` = somme des quotas attribués aux ressources canoniques ; `used` = usage mesuré ; distinguer `pending/reserved` et les écarts détectés.
- La somme des quotas engagés, en tenant compte des réservations en cours, ne dépasse pas le plafond. Pas de surprovisionnement au MVP.
- Les quotas de taille des ressources gérées dans l’allocation sont finis et activés dans Ceph. Ne jamais interpréter une valeur signifiant « illimité », « désactivé » ou « inconnu » comme une attribution nulle disponible. Vérifier la sémantique RGW (zéro, négatif, champs absents) par version/capacité.
- Les quotas effectifs sont appliqués par Ceph RGW. L’allocation est un mécanisme de gestion des plafonds logiques, pas un quota Ceph natif multi-comptes, ni une réservation de capacité physique, ni une garantie d’absence de dépassement instantané avec les caches RGW.
- Ne pas libérer une capacité avant confirmation de la réduction ou de la suppression effective sur le backend. Pour une baisse sous l’usage courant, prévoir une validation explicite et un comportement documenté (MVP : refuser ou imposer une régularisation fournisseur). Ne pas supprimer de données pour satisfaire une baisse de quota.
- Éviter le double comptage après rattachement, import, alias/multisite ou conversion d’un RGW User en membre d’un Account. Prévoir une procédure explicite de migration, ou bloquer les cas non supportés.

### 1.4. UX, déploiement et rétrocompatibilité

- Feature Organizations optionnelle, désactivée par défaut sur nouvelle installation et mise à niveau. Choisir le nom/format du switch selon les conventions existantes.
- Sans organisation, aucune régression de comportement, pas de création automatique d’une organisation par défaut, pas de `NULL` interprété comme un accès universel.
- Une désactivation après utilisation masque le workspace et bloque les nouvelles opérations déléguées, **mais ne désactive jamais les contrôles de périmètre ni d’allocation** déjà établis. Préserver la capacité de régularisation par l’administration globale ; ne pas effacer de ressources ou droits stockés.
- Admin : configuration globale des organisations et allocations, rattachement, supervision. Organization : nouvelle surface contextualisée, réutilisant les écrans/composants et services d’Admin. Manager, Portal, Browser : expérience habituelle sur les ressources explicitement autorisées.
- Prévoir la surface Organization dans les profils de déploiement destinés aux clients, sous contrôle explicite. Ne pas exposer les routes Admin privilégiées à une installation user-facing pour fournir cette feature. Vérifier Helm, Compose, manifestes, ingress et les options de runtime existantes.
- Pas de facturation, de sous-organisations, de revente transitive, de pooling automatique, de synchronisation d’identités inter-instances ni de fédération opérationnelle dans le MVP.

---

## 2. Vue d’ensemble des lots

| Lot | Intitulé | Dépendance | Résultat à la fin du lot |
|---:|---|---|---|
| 0 | Audit et décisions techniques | — | Cartographie du code et plan affiné validés |
| 1 | Domaine et migrations | 0 | Modèle persistant, sans exposition ni changement de comportement |
| 2 | Autorisation et isolation | 1 | Frontière organisationnelle vérifiée avant délégation |
| 3 | Allocations et provisioning | 2 | Contrôle de capacité, quotas RGW et réconciliation |
| 4 | Administration fournisseur | 3 | Création, configuration et rattachement de ressources via Admin |
| 5 | API d’administration déléguée | 4 | Capacités déléguées utilisables par des sessions UI, testées sans frontend |
| 6 | Workspace Organization | 5 | Console client opérationnelle, accès et déploiement maîtrisés |
| 7 | Usage, Cost, alertes et audit | 6 | Reporting organisationnel et opérationnel complet |
| 8 | Qualification, documentation et release | 7 | MVP prêt pour essai externe contrôlé |
| 9 | API de provisioning inter-instances | MVP validé | Contrat machine-to-machine limité aux allocations |
| 10 | Fédération BucketReef | 9 | Consommation d’une allocation distante depuis une instance autonome |

Les lots 0 à 8 constituent le MVP. Les lots 9 et 10 sont des évolutions distinctes, à spécifier plus précisément après retour d’expérience. Il est possible de scinder un lot volumineux en plusieurs pull requests, mais pas de rendre publiques les mutations tant que leurs contrôles de sécurité ne sont pas validés.

---

## 3. Plan détaillé par lot

### LOT 0 — Audit du code et validation de la conception

**Objectif :** partir du code réellement présent sur la branche cible, et non supposer que la documentation décrit toutes les subtilités de l’implémentation.

Travail Codex :

- Lire `AGENTS.md`, les instructions du dépôt et la documentation développeur ; identifier la branche, les migrations actuelles et les commandes de tests.
- Cartographier les modèles UI User/UI Group/membres, S3Account/S3User, endpoints, associations et credentials ; relever les contraintes et la canonicalisation RGW existantes.
- Identifier les contrôles de rôles globaux, le service de droits effectifs (notamment `EffectiveAccessService` s’il existe sous ce nom), la résolution des contextes d’exécution et les contrôles des workspaces. Relever les chemins qui n’utilisent pas le service commun.
- Recenser tous les chemins de création/import/modification/suppression et de mise à jour des quotas, y compris Ceph Admin et workflows internes. Vérifier les capacités Admin Ops des versions RGW supportées, notamment Squid/RHCS.
- Examiner l’authentification locale, OIDC/LDAP, JIT, liaison des identités, changement de rôle, protections MFA, sessions, API tokens, partage Portal, outils cross-contextes, liens directs S3, connexions privées et mécanismes de révocation.
- Recenser les job schedulers, usages/quotas, coût, exports, notifications, audit et déploiements susceptibles de traverser le périmètre de l’organisation.
- Identifier les moyens existants pour transactions/verrouillage, workflows durables, opérations idempotentes, réconciliation et tests PostgreSQL/SQLite. Relever les différences entre DB supportées.
- Comparer ce plan au code et produire une note d’architecture (ADR ou document selon le dépôt) avec les écarts, décisions proposées, migrations, diagramme des dépendances, principaux risques et tests. Confirmer les règles concernant les utilisateurs globaux délégués et les contextes hors MVP.

**Sortie attendue :** rapport d’audit, cartographie des fichiers/services/routes réels, matrice des permissions, conventions de données et liste des décisions à valider. Exécuter un ensemble de tests existants de référence, consigner les éventuelles défaillances préexistantes.

**Critère de clôture :** aucune modification fonctionnelle en phase d’audit ; pas de lancement automatique de l’implémentation avant validation du plan affiné.

### LOT 1 — Modèle de données et migrations rétrocompatibles

**Objectif :** poser un socle persistant minimal, sans permettre à l’UI ni aux API publiques de créer des périmètres non protégés.

Travail Codex :

- Ajouter Organization, StorageAllocation et les associations d’administration contextualisées. Inclure identifiants stables, état de lifecycle minimal et timestamps selon les conventions du projet.
- Ajouter un rattachement organisationnel nullable aux UI Users/Groups, et un rattachement allocation nullable aux S3Account/S3User autonomes. Conserver la relation indirecte org via allocation.
- Ajouter clés étrangères, indexes et contraintes d’unicité nécessaires ; empêcher suppression en cascade involontaire de ressources réelles ou de credentials ; initialiser toutes les ressources existantes sans rattachement.
- Prévoir les structures de réservation/état d’opération requises si l’audit les confirme ; autrement les ajouter seulement au lot 3.
- Introduire le feature flag désactivé par défaut avec validation backend ; pas de nouvelles routes mutatrices publiques avant les lots suivants.
- Ajouter les migrations, relations ORM, schémas internes et tests du domaine. N’introduire aucun rôle global supplémentaire.

**Tests :** migration d’une base existante avec comptes, users, groupes et associations ; migration DB vide ; intégrité FK, unicité, absence de cascade indésirable ; résultats des API et droits legacy identiques. Tester les DB officiellement supportées, avec les pratiques de rollback/backup du projet.

**Clôture :** installation neuve et mise à niveau réussies, aucune nouvelle permission ni modification de données RGW. Organisation non visible aux utilisateurs.

### LOT 2 — Isolation et droits effectifs

**Objectif :** rendre le périmètre organisationnel incontournable pour les opérations UI avant de déléguer la moindre administration.

Travail Codex :

- Centraliser la résolution du scope organisationnel et les gardes d’accès ; distinguer appartenance, droits directs/hérités, autorisations globales, droits Organization Admin, accès du contexte et capacités de stockage.
- Implémenter les droits d’administration directs et par groupe. Un utilisateur global explicitement délégué peut administrer plusieurs organisations, sans transformer ces délégations en accès globaux. Limiter les délégations et changements de scope à l’autorité compétente.
- Valider les associations (création, update, suppression) et le membership des groupes ; contrôler les appels directs, sélecteurs de contexte, listes, recherches, exports, erreurs, notifications et objets enfants. Ne jamais se fier au seul org ID transmis par le client.
- Contrôler l’administration des identités, les changements de rôle, les actions sensibles et l’invalidation des sessions/caches/droits après révocation. Conserver les protections de sécurité existantes ; ne pas permettre la prise de contrôle d’une identité globale ou externe.
- Traiter le rattachement, détachement ou transfert comme opérations privilégiées à préparer : rapport d’impact, contrôle des liens existants (droits, groupes, partages, jobs, identités d’exécution), refus si ambigu. Ne pas autoriser de transfert libre par l’administrateur délégué.
- Appliquer le périmètre aux ressources hors MVP et opérations transverses selon les règles validées au lot 0. Une fonctionnalité non cloisonnée reste indisponible aux membres/délégués concernés jusqu’à qualification.
- Étendre l’audit des décisions de sécurité et la provenance des droits si nécessaire ; aucune modification de quota ou UI de délégation publique dans ce lot.

**Tests :** A ne peut ni lister, ni lire, ni muter B même en forgeant IDs, filtres, pagination, exports et contexte d’exécution ; groupe invalide rejeté ; scopes hérités valides ; intervenant global A/B limité aux deux ; admin délégué sans droit Manager/Portal/Browser implicite ; pas d’élévation de rôle, pas de gestion globale des identités ; révocation active ; feature off ne relâche pas les frontières ; non-régression de tous les anciens workflows globaux.

**Clôture :** suite d’isolation négative complète verte ; revue spécifique sécurité. Ne pas exposer d’API organisationnelle mutatrice avant validation.

### LOT 3 — Allocations, contrôle des quotas et provisioning

**Objectif :** garantir l’enveloppe de capacité au niveau du plan de contrôle et réutiliser les mécanismes Ceph existants.

Travail Codex :

- Introduire un service transactionnel commun de gestion des allocations, utilisable par les services métier sans dépendre d’une session web spécifique ; noms à adapter au dépôt.
- Résoudre le backend/audience canonique, vérifier les capacités nécessaires, empêcher les doubles rattachements et les identités dupliquées.
- Implémenter calcul de plafond/attribué/réservé/disponible, validation des quotas finis et normalisation des unités ; garder les statistiques d’usage séparées de la décision d’attribution.
- Pour création/import/augmentation, réserver atomiquement la capacité avant l’appel RGW ; confirmer après vérification ; utiliser un identifiant d’opération stable et une stratégie de reprise/idempotence. Ne pas maintenir une transaction DB longue pendant un appel réseau si le mécanisme de réservation durable permet d’éviter cela.
- Lors d’une réduction/suppression, conserver l’engagement tant que le résultat RGW n’est pas confirmé. En cas de timeout ou de résultat inconnu, maintenir la réservation et réconcilier ; pas de libération sur une simple erreur HTTP. Ne jamais déclencher une purge de données implicite en compensation.
- Réutiliser les services existants de provisioning Account/User, root credentials, quotas et vérification. Pour un nouveau compte géré, appliquer et vérifier le quota avant de l’exposer à des utilisateurs/credentials ; gérer les mesures compensatoires sans supprimer une ressource potentiellement utilisée.
- Faire passer les modifications de quotas des ressources allouées via le service commun, y compris dans les chemins Admin/Ceph Admin concernés ; si un chemin break-glass est nécessaire, l’autoriser uniquement au fournisseur, l’auditer, signaler la non-conformité et bloquer l’aggravation.
- Ajouter un job de réconciliation idempotent selon l’infrastructure existante : drift externe, ressources manquantes, quota désactivé, échec partiel, état en attente trop ancien et reconstruction de l’inventaire. Aucune correction destructrice ou automatique d’un cas ambigu.
- Réserver au fournisseur les réductions d’enveloppe, choix de backend, rattachement depuis l’existant et interventions de régularisation.

**Tests :** 200 TiB → 170 attribués → 30 libres ; tentative +40 refusée ; deux créations en concurrence ne dépassent jamais la capacité (test avec DB adaptée à la concurrence réelle) ; quota illimité/inconnu refusé ; compte et user autonome comptés une seule fois ; panne avant/après appel RGW et crash entre étapes ; retry sans doubler une ressource ; réduction en attente ne libère rien ; drift bloquant et régularisation ; identité alias/multisite ; baisse sous usage existant ; quota monitoring existant préservé.

**Clôture :** service testé indépendamment des routes/UI ; preuve des chemins de mise à jour couverts ; validation sur un RGW de test compatible avec les versions supportées, sans opération sur un cluster de production.

**Évolution post-MVP :** le périmètre multisite (realm) est implémenté — voir la note 1.1 sur le `scope_kind`/`scope_key` matérialisés, la contrainte d’unicité par périmètre, et le scénario fonctionnel `tests_ceph_functional/test_multisite_allocation_flow.py` (unicité par realm, cycle provision/quota/suppression via l’endpoint canonique). La qualification live de la réplication des quotas sur zones non-master reste un gate avant tout élargissement de release.

### LOT 4 — Administration globale dans Admin

**Objectif :** permettre au fournisseur de mettre en service une organisation sans encore exposer une console client.

Travail Codex :

- Ajouter les routes et écrans Admin Organizations, conformément aux autres ressources Admin : liste, création, édition, état, membres/groupes, administrateurs, allocations et ressources liées. Un delete n’est autorisé que si l’organisation/l’allocation est vide et sans opérations en attente ; sinon archivage ou workflow explicite selon les conventions.
- Ajouter filtres Organization sur UI Users, UI Groups, RGW Accounts, RGW Users ; utiliser les pickers, avatars, formulaires, validations et composants existants.
- Permettre l’attribution d’une enveloppe et de droits, l’affectation contrôlée de nouveaux utilisateurs et le rattachement de comptes/users existants : prévisualiser les effets, les droits incompatibles, les quotas, le scope RGW et les réservations ; appliquer seulement après validation. Empêcher tout changement silencieux d’identité Ceph/données.
- Fournir un mécanisme explicite de régularisation (drift et états partiels), sans contourner le ledger. Protéger les mutations sensibles avec les garde-fous existants.
- Ajouter le switch et les restrictions fournisseur de manière minimale : restrictions nécessaires à la sécurité, pas une seconde hiérarchie générique de policies. Réutiliser les mécanismes de feature policies (une prohibition globale reste contraignante).
- Ne pas exposer les secrets Admin Ops ni dupliquer les services backend de création/modification.

**Tests :** création/modification avec rôles Admin adéquats, refus pour autres utilisateurs, import/rattachement atomique au sens du workflow, collisions, quotas incompatibles, refus de suppression non vide, détection droits hérités incompatibles, affichage de disponibilité et erreurs partielles ; tests UI et API.

**Clôture :** un opérateur interne sait configurer une organisation, 2 allocations et des ressources existantes/nouvelles, puis contrôler leurs limites depuis Admin.

### LOT 5 — API d’administration déléguée

**Objectif :** offrir les transactions métier de l’Organization Admin via une surface backend strictement contextualisée, avant de créer son frontend.

Travail Codex :

- Créer une surface API dédiée (ex. `/api/organizations/...`, à confirmer), gardée par les droits spécifiques et un scope serveur. Ne pas rendre les routes `/api/admin` accessibles à un `ui_user` par simples adaptations des checks globaux.
- Exposer uniquement : organisations administrables, allocations en lecture, gestion autorisée des comptes/users et quotas, UI Users/Groups propres au scope, associations Manager/Portal/Browser compatibles et options fournisseur autorisées.
- Réutiliser les services de provisioning, ledger et identité des lots précédents, les schémas d’entrée et validations cohérentes. Empêcher la modification du plafond de l’allocation, endpoint, tenant technique ou autres champs d’autorité via mass assignment.
- Prévoir la création/invitation de membres avec les protections d’authentification validées au lot 0 ; pas de modification des rôles globaux, providers OIDC/LDAP, paramètres MFA globaux, attributions hors organisation ou des identités globales. Les opérations sensibles restent sur sessions interactives et protections existantes. Pas de nouveau token machine en MVP.
- Encadrer la suppression des comptes et des membres, désactivation/révocation et opérations asynchrones. Les actions destructives sont explicites, contrôlées et auditées ; l’arrêt d’un accès UI ne signifie pas automatiquement suppression d’un compte RGW ou de ses données.
- Définir les contrats d’erreur (périmètre inaccessible, capacité insuffisante, état réconciliation, fonctionnalité prohibée, droits/capacités insuffisants) selon les conventions ; éviter les fuites d’existence ou de données d’une autre organisation.

**Tests :** tests d’intégration de toutes les routes en positif et négatif, sessions/fonctions/permissions, accès direct par ID forgé et champs inattendus, restrictions fournisseur, tentative de dépassement concurrent, revocation de délégation pendant une opération (politique d’exécution définie), audit et résultats partiels. Réutiliser les cas du lot 2.

**Clôture :** scénario complet automatisé sans frontend ; aucune exposition globale ni contournement de quota ; validation de sécurité avant activation de la surface sur un déploiement accessible aux clients.

### LOT 6 — Workspace Organization et déploiements

**Objectif :** construire la console de délégation en limitant la dette frontend et en respectant les profils de runtime.

Travail Codex :

- Ajouter Organization au sélecteur de workspace si la feature, la surface du runtime et un grant effectif l’autorisent. Les utilisateurs ordinaires n’y ont pas accès. Choix explicite du contexte pour un administrateur global délégué à plusieurs organisations.
- Créer tableau de bord simple : allocation par backend, attribué/utilisé/disponible, réservations en cours et état de conformité. Afficher des valeurs inconnues/obsolètes explicitement et ne pas les présenter comme zéro.
- Réutiliser les layouts, composants et formulaires Admin pour RGW Accounts, RGW Users, UI Users & Groups, associations de droits et quotas. Séparer la logique de fetch/mutation et les capacités UI sans dupliquer les services métier ni les pages entières inutilement.
- Afficher uniquement les actions autorisées ; la sûreté est garantie par les API. Conserver les actions/formulaires Manager, Portal et Browser et leurs droits indépendants ; ne pas inventer un nouveau contexte S3 d’organisation.
- Ajouter routes, navigation, i18n (toutes les langues maintenues selon les conventions), empty states, erreurs, loading/retry et responsive UI. Préserver le switch de contexte existant.
- Intégrer le runtime/surface aux profils et aux manifests Helm/Compose/configurations correspondantes. Autoriser son exposition côté clients sans monter les routes Admin globales ; mettre à jour les checks de disponibilité, notes d’exploitation et configuration des reverse proxies.

**Tests :** scénario de deux organisations, utilisateur global délégué, membre non admin, switch multi-org, feature disabled, deep link interdit, navigation et autorisations, affichage quota et drift, déploiements full/admin/user selon contrat et absence de routes globalement privilégiées dans le profil externe. Régression Manager/Portal/Browser.

**Clôture :** premier parcours opérationnel de bout en bout fournisseur → organisation → compte → utilisateur final ; UI et déploiement approuvés avant élargissement.

### LOT 7 — Reporting, alertes et audit

**Objectif :** exploiter les collectes existantes plutôt que construire un système parallèle de comptabilité.

Travail Codex :

- Agréger les statistiques de ressources canoniques par allocation/organisation, utiliser les snapshots existants avec timestamp, couverture et état de fraîcheur. Ne pas doubler une ressource via plusieurs endpoints.
- Exposer usage et quotas par organisation, notifications d’approche du plafond, drift, échecs de provisioning et opérations en attente aux destinataires autorisés ; définir les seuils en réutilisant les mécanismes d’alertes existants lorsque possible.
- Adapter Cost/Cost Explorer et exports si activés : coût estimé agrégé par org/allocation suivant les données et couverture disponibles. Pas de tarifs clients, factures ou refonte de Cost.
- Ajouter filtres d’audit et inventaire des droits effectifs, actor, cible, organisation, allocation, provenance, opérations avant/après (sans secrets), correlation ID et résultat. Distinguer audit plan de contrôle et logs S3 natifs.
- Documenter le sens historique des chiffres après transfert : les snapshots/rapports historiques ne doivent pas être réattribués silencieusement au nouveau propriétaire ; définir conservation minimale ou préciser la limite du reporting historique.

**Tests :** agrégation mixte Accounts/Users, multi-backend, snapshots manquants/partiels, unités, non-double-comptage, coût désactivé, exports strictement scope-aware, alertes reçues par les bons acteurs et absence de fuite inter-org, traces de réconciliation et transferts.

**Clôture :** indicateurs cohérents avec les sources actuelles et visibles uniquement aux périmètres autorisés.

### LOT 8 — Qualification, documentation et release du MVP

**Objectif :** valider la fonctionnalité avec une configuration réaliste et vérifier qu’elle ne modifie pas les installations non multi-organisations.

Travail Codex :

- Exécuter les suites backend, frontend, lint/types, migrations, API, construction et Helm/Compose prévues par le dépôt ; identifier explicitement les tests non exécutés et les échecs préexistants.
- La qualification doit inclure SQLite/PostgreSQL selon support du projet, et Ceph RGW de lab avec versions/capacités représentatives. Tester la concurrence réelle et les interruptions réseau/job/backend. Ne pas écrire sur un environnement de production.
- Faire une revue de sécurité dédiée : droits cumulatifs, groupes, scopes globaux, IDOR, search/export, ressources indirectes, secrets, API tokens non autorisés, sessions, jobs asynchrones, alertes, audit, limites fournisseur et feature flag.
- Qualifier une migration depuis une version existante sans organisation, puis onboarding d’une ressource existante, activation/désactivation de la feature et restauration selon procédures de backup DB + secrets du projet.
- Documenter guide Admin fournisseur, workspace Organization, modèle de sécurité, quotas, états de réconciliation, procédures de rattachement et sortie, topologies supportées, limites connues, configuration/surfaces de déploiement. Ajouter documentation développeur, changelog et exemples, en cohérence avec la documentation maintenue.
- Préparer une démo ou des données de test statiques suivant les conventions existantes. Versionner le lot ; ne proposer activation par défaut ou publication qu’après validation de Laurent.

**Critères de release :** tous les gates sécurité et quota validés ; non-régression legacy ; documentation complète ; inventaire des limites et tests non couverts ; au moins un scénario de provisioning réussi sur RGW de test et un scénario de récupération après échec partiel. Si le lab RGW n’est pas disponible, conserver le statut « non qualifié sur backend réel » et ne pas déclarer la feature prête pour une production externe.

---

## 4. Extension future — ne pas développer dans les lots MVP

### LOT 9 — API de provisioning inter-instances

**Objectif :** exposer les mêmes services d’allocation/provisioning à une identité technique distante, de façon indépendante des UI Users.

- Définir une identité de service et un grant explicite sur une ou plusieurs allocations, scopes/opérations minimales, expiration, rotation, révocation, audit, TLS et limites d’utilisation ; réutiliser les briques de tokens actuelles sans élargir les privilèges des tokens Admin globaux.
- Versionner le contrat : découverte des capacités, inventaire, provision/update/delete explicite, quotas, usage, état asynchrone/reprise et idempotence. Ne pas fédérer les mutations d’identités UI globales.
- L’instance fournisseur reste seule autorité sur le plafond, les quotas appliqués et l’inventaire des ressources RGW qu’elle héberge. Exposer aucune clé Admin Ops.
- Contrôler la délivrance/transmission des credentials par compte indispensables à Manager/Portal, avec stockage sécurisé, journalisation sans secrets et une seule autorité de rotation. Couvrir les fonctionnalités nécessitant des privilèges d’administration RGW par des opérations étroites de l’API fournisseur.
- Tests de contrat, rejeu, révoqué/expiré, isolation A/B, retry/disponibilité et opérations partielles ; compatibilité négociée entre versions.

### LOT 10 — Fédération BucketReef

**Objectif :** permettre à une instance consommatrice d’importer des allocations fournies par une instance tierce, puis d’y gérer ses propres utilisateurs/organisations.

- Enregistrer une relation de confiance fournisseur/consommateur, vérifier l’endpoint de contrôle et ses capacités ; gestion explicite des secrets et cycle de vie de la connexion.
- Représenter les allocations distantes via un fournisseur de provisioning distinct, sans créer un deuxième système de quota. Une allocation distante est un miroir synchronisé de l’autorité fournisseur ; les sous-attributions locales éventuellement autorisées ne dérogent jamais à la validation du fournisseur.
- Réutiliser les modèles Account/User locaux (référence distante stable, provenance, identifiant canonique, état) et les services de contexte existants. Éviter la création de doublons et toute exécution d’Admin Ops directe distante non autorisée.
- Les utilisateurs et groupes restent gérés par l’instance consommatrice. Pas de DB partagée, ni de synchronisation générale des identités, ni de Ceph multisite obligatoire, ni de proxy S3 supplémentaire requis ; le stockage reste chez le fournisseur.
- Gérer synchronisation, désynchronisation, partition réseau, credential rotation, révocation/offboarding et audit fournisseur (identité technique + corrélation, sans confiance implicite dans un actor déclaré par l’instance cliente). Définir les conséquences des droits révoqués sur les credentials S3 existants.
- Commencer par une relation bilatérale sans délégation transitive/revente de quotas ni boucle de fédération. Valider A fournisseur/B consommateur et, séparément, leurs rôles inversés, plus indisponibilité du control plane et continuité data plane lorsqu’autorisée.

**Gate :** rédiger un ADR et un plan de menace spécifiques avant ces lots. La fédération n’est pas une preuve d’isolation data plane ou un mécanisme de réplication/migration de données.

---

## 5. Matrice minimale de qualification du MVP

| Cas | Résultat attendu |
|---|---|
| Ancienne installation, aucun rattachement, feature off | Comportement et droits inchangés. |
| Organisation A et B, utilisateur/admin A | Aucune découverte, lecture ou modification non autorisée de B, y compris API directe, objets enfants et exports. |
| Organization Admin A sans droit S3 | Administre A ; pas d’accès Manager/Portal/Browser implicite. |
| Utilisateur global explicitement délégué à A/B | Peut administrer A/B selon ses grants, pas une troisième organisation ; aucune promotion globale. |
| UI User A dans UI Group B ou global incompatible | Association/membership rejeté. |
| Rôle hérité valide, grant direct en moins | Droits effectifs selon mécanisme cumulatif existant ; pas de révocation erronée d’un grant hérité. |
| Utilisateur A tente de changer son rôle global ou gérer un intervenant global | Refus et audit conforme. |
| 200 TiB d’allocation, 170 assignés, demande +40 | Refus sans création RGW ni réservation résiduelle. |
| Deux demandes +20 sur 30 TiB libres | Une seule est admise si elles se concurrencent ; aucun dépassement. |
| Quotas inconnus, désactivés, illimités ou compte identifié deux fois | Refus/état non conforme, pas de faux espace disponible. |
| Erreur RGW après effet possible | Réservation retenue jusqu'à confirmation/réconciliation ; retry idempotent. |
| Baisse ou suppression non confirmée | Aucune libération de capacité prématurée. |
| Modifications de quota via Admin/Ceph Admin ou hors application | Service commun ou exception privilégiée auditée ; drift détecté et aggravation bloquée. |
| Rattachement d’un compte existant avec grants incompatibles | Prévisualisation et refus tant que non régularisé ; aucune migration Ceph implicite. |
| Feature désactivée après création d’organisations | Workspace et nouvelles opérations déléguées indisponibles ; isolation et plafonds conservés ; remédiation globale possible. |
| Workspace Organization sur profil user-facing | Routes déléguées disponibles si configurées ; routes Admin globales absentes/interdites. |
| Stats/cost/exports/alertes/audit A | Pas de données ou de notifications de B ; couverture incomplète présentée honnêtement. |
| Suppression ou suspension d’une organisation | Pas de purge implicite, pas de quotas libérés tant que les ressources existent ; procédure de révocation explicitement documentée. |

## 6. Consigne réutilisable pour lancer chaque lot dans Codex

Copier ce document dans le dépôt (par exemple `doc/` ou `docs/`, selon les usages), puis utiliser un prompt similaire pour chaque session Codex :

```text
Implémente uniquement le LOT <N> du plan Organizations & Delegated Storage Administration.

Lis AGENTS.md et les instructions du dépôt, ainsi que le plan et les livrables
validés des lots précédents. Vérifie la branche, les conventions et l’état réel du
code avant de modifier quoi que ce soit. Pour le LOT 0, ne fais aucune modification
fonctionnelle : produis l’audit et la proposition de décisions à valider.

Pour les lots d’implémentation :
1. Cartographie les points d’intégration et propose un plan court pour ce lot.
2. Réutilise les modèles, services, résolveurs de droits, formulaires, patterns
   et tests existants ; n’introduis pas un deuxième système d’autorisation.
3. Respecte les invariants d’isolation et de quotas, le feature flag, la
   compatibilité des installations sans organisation et les critères de clôture.
4. Ne commence aucun lot suivant et évite les refactors non nécessaires.
5. Si un arbitrage fonctionnel ou de sécurité manque, expose le problème et
   demande validation plutôt que d’élargir silencieusement le périmètre.
6. Ajoute les tests positifs et négatifs, exécute les suites pertinentes et mets
   à jour les docs techniques impactées. Pas d’accès en écriture à la production.
7. Termine par un compte rendu : fichiers modifiés, décisions, migrations,
   tests exécutés et résultats, vérifications non réalisées, limites, risques
   résiduels et critères de clôture. Laisse les changements prêts à être relus.

Ne déclare pas le lot terminé si ses critères de sécurité/quota ne sont pas
validés ; ne crée pas de commit/push/release sans consigne du mainteneur.
```

**Mode de conduite recommandé :** un lot validé = un ensemble cohérent de commits/PR, avec contrôles CI et validation manuelle de Laurent avant passage au prochain. Actualiser le plan et les ADR lorsque des hypothèses sont invalidées par le code. Les lots volumineux peuvent être scindés en sous-lots (backend, frontend, tests) tout en conservant leurs gates ; ne pas fusionner une API exploitable non protégée.

## 7. Références à confronter au code au lot 0

- BucketReef : https://github.com/ksperis/bucketreef
- Modèle UI/identité et exécution : https://docs.bucketreef.ksperis.com/developer/en/architecture/identity-and-execution/
- Feature policies : https://docs.bucketreef.ksperis.com/developer/en/architecture/feature-policies/
- Admin : https://docs.bucketreef.ksperis.com/admin/en/platform/
- Profils de déploiement : https://docs.bucketreef.ksperis.com/admin/en/configuration/deployment/
- Sécurité / API tokens : https://docs.bucketreef.ksperis.com/admin/en/security/api-tokens/
- Monitoring des quotas : https://docs.bucketreef.ksperis.com/admin/en/operations/quota-monitoring/
- Ceph Squid Accounts : https://docs.ceph.com/en/squid/radosgw/account/
- Ceph Squid quotas : https://docs.ceph.com/en/squid/radosgw/admin/#quota-management

**Limite de ce document :** le modèle et les points d’intégration sont issus de la réflexion fonctionnelle et de la documentation publique consultée précédemment. Aucun audit exhaustif de la branche courante ni test de code n’a été réalisé à ce stade. Le lot 0 est donc obligatoire avant de figer les tables, les chemins de fichiers, les contrats API et les arbitrages signalés.
