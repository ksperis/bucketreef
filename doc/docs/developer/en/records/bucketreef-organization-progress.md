# Délégation multi-organisation — suivi d’implémentation

Branche : `wip-organizations-and-delegation`. Références :
[plan](bucketreef-organization-implementation-plan.md) et
[audit du lot 0](bucketreef-organization-lot-0-audit.md).

| Lot | État | Critère de passage |
| --- | --- | --- |
| 0 — Audit | Terminé | Cartographie du code et décisions D1–D4 dans la note d’audit. |
| 1 — Socle | Validé | Installation neuve et migration de données historiques, parité avec les modèles, aucun accès supplémentaire. |
| 2 — Isolation | Validé | Frontière testée avec délégation activée et désactivée, sans mutation publique. |
| 3 — Allocation et provisioning | Validé sur les backends indiqués | Réservation durable, contrôle des écritures, concurrence et réconciliation testées sur SQLite, PostgreSQL et RGW compatible. |
| 4 — Administration fournisseur | Validé | Configuration et rattachement contrôlés par le fournisseur. |
| 5 — API déléguée | Validé | Parcours backend par session UI et refus hors périmètre. |
| 6 — Workspace | Validé | Parcours UI authentifié et montage indépendant des surfaces fournisseur. |
| 7 — Reporting | Validé | Usage, coût, alertes et audit cloisonnés. |
| 8 — Qualification | Validé pour un pilote contrôlé | Migration, restauration, isolation et récupération vérifiées sur les backends qualifiés. |

## Lot 1 — Socle persistant

- `0293_organization_foundation` ajoute les organisations, leurs délégations
  directes et par groupe, et une allocation par organisation et endpoint
  de gestion canonique. Les quotas restent des octets (`BIGINT`). Le budget
  engagé et les intentions de mutation relèvent du lot 3.
- Les UI Users et groupes existants gardent `organization_id = NULL`. Les
  RGW Accounts et RGW Users gardent `storage_allocation_id = NULL` : leur
  organisation sera déduite de l’allocation. Les relations vers les
  organisations, allocations et endpoints sont restrictives. L’identité
  ou le groupe supprimé peut seulement emporter son propre grant.
- `organizations_enabled` est désactivé sur installation neuve et mise à
  niveau. Le schéma n’ouvre aucune route. Le downgrade refuse de supprimer
  le schéma dès qu’une organisation existe.
- PostgreSQL 16 : `alembic upgrade head` réussi et 8 tests existants réussis.
- SQLite : 163 tests réussis, avec migration d’une base peuplée, conservation
  des grants, contrôle des FK, parité du schéma et refus d’un downgrade qui
  supprimerait des organisations.
- Frontend : vérification TypeScript et 107 tests ciblés réussis.
  Documentation : génération du schéma vérifiée et build strict réussi.

## Lot 2 — Frontières d’autorisation

- `EffectiveAccessService` résout les délégations actives indépendamment des
  droits S3. Les associations natives directes et héritées sont filtrées
  sur le périmètre avant agrégation, y compris les grants Browser ; seules
  les identités globales héritent du groupe système `All Users`.
- Validation de périmètre dans les services d’associations existants et
  dans les points d’entrée de Manager, Portal et Browser. Le pilote exclut
  les connexions manuelles/partagées, OpenStack et les outils transverses
  pour les membres. Les liens publics Portal et la gestion des collaborateurs
  via demandes Portal sont indisponibles sur les comptes alloués.
- Avec une ressource allouée, le login S3 et l’exécution des sessions S3
  BucketReef déjà émises sont bloqués sur l’instance. Préserver les clients
  S3 natifs et les installations sans ressources allouées.
- 687 tests backend ciblés réussis, notamment en injectant des liens obsolètes
  entre organisations et avec le réglage de délégation activé puis désactivé.

## Lot 3 — Enveloppes et quotas natifs

- `0294_storage_allocation_operations` conserve le quota confirmé par
  ressource et la réservation par opération. Les mutations réseau suivent un
  engagement local, puis seule la relecture native permet de le confirmer.
  Après un résultat ambigu, le même identifiant ne rejoue pas l’écriture.
  Le cron de supervision réconcilie les quotas et les suppressions vérifiées
  et bloque toute aggravation en présence de dérive ou de capacité incertaine.
- Le pilote exige un endpoint Ceph canonique lié à une zone autonome
  vérifiée par RGW. Deux enregistrements pour une zone, une zone inconnue et
  une zone rattachée à un realm ne sont pas admis. Les mutations historiques
  vérifient les identités natives indépendamment de l’alias utilisé.
- Lab Docker isolé sur loopback : **Umbrella 21.2.0** a confirmé les deux
  types de provisioning, le refus S3 au-delà d’un plafond, le refus d’une
  baisse sous usage existant, la conservation de la limite en objets, ainsi
  que la réconciliation d’un quota de 40 TiB et d’une suppression après
  perte de la réponse RGW. **Squid 19.2.3** a réussi les scénarios User.
- Squid 19.2.3 n’applique pas le quota Account malgré le succès du PUT ;
  Tentacle 20.2.2 a relu 0 après une demande de 40 TiB. Les workflows de
  quota Account alloué exigent une réponse de zone authentifiée identifiant
  Umbrella. Les backports RHCS et les topologies multisite restent non
  qualifiés.
- Validation : 565 tests backend ciblés avant la sérialisation des mutations
  historiques ; 268 tests de régression et d’intégration après sérialisation
  (dont PostgreSQL 16 et la concurrence sur les deux moteurs) ; 3 scénarios
  Umbrella et 2 scénarios Squid ; génération du schéma et build strict
  de la documentation réussis.

## Lot 4 — Administration fournisseur

- **Admin → Organizations** : création, édition et suspension, délégations
  directes et par groupe, allocations et ressources liées. Les mutations
  utilisent la session Admin interactive et le contrôle WebAuthn existant.
  Les quatre inventaires Admin disposent d’un filtre par organisation.
- La prévisualisation et la revalidation bloquent les affectations ou
  rattachements incompatibles. Les quotas, clés et données RGW restent en
  place lors du rattachement. Pour un Account, le service contrôle aussi
  les Users autonomes enregistrés qui pourraient appartenir au compte.
- L’Admin peut réconcilier un résultat confirmé, restaurer le quota enregistré
  et vérifier une régularisation faite hors application. La réservation n’est
  libérée qu’après preuve de l’état natif attendu.
- Validation : 204 tests backend de régression, puis 182 après ajout des
  gardes d’inventaire et 15 tests d’intégration avec PostgreSQL. Quatre
  scénarios natifs Umbrella ont réussi, dont la récupération d’un
  provisioning partiel. TypeScript, 154 tests frontend et build strict
  de la documentation réussis.
- Chromium authentifié : création par l’UI (HTTP 201), rechargement du
  détail et affichage mobile réussis. Le harnais passe 19 scénarios ;
  les trois échecs (composition Ceph Admin et hauteur des contrôles
  à 390 px en thèmes clair et sombre) sont reproduits sur `1766198c5`
  avec le même harnais, où 18 scénarios passent.

## Lot 5 — API d’administration déléguée

- `/api/organizations` requiert une session UI, une délégation effective
  et une vérification récente pour les mutations. Les options fournisseur,
  les autres organisations et les sessions S3 ou bearer sont exclues.
- Les membres et groupes proviennent du périmètre validé côté serveur.
  Les noms de groupes sont uniques dans leur propre périmètre depuis
  `0295_scoped_ui_group_names`. D2 réserve l’identité, la réactivation et
  la suppression native au fournisseur.
- Le ledger vérifie à nouveau la délégation à la prise en charge puis
  au terme des vérifications natives avant la première écriture. Une
  opération déjà envoyée termine ses vérifications de quota. Un résultat
  incertain est consultable (HTTP 202) sans rejouer la mutation.
- Validation : 164 tests SQLite, 21 tests PostgreSQL 16 et six scénarios
  RGW Umbrella. Les scénarios délégués provisionnent un Account et un
  User, observent la réservation après perte de réponse et confirment
  le quota par réconciliation. Build documentaire strict et schéma vérifiés.
  La suppression du compte du lab a utilisé le nettoyage natif du fixture ;
  le profil Admin Ops du lab ne prouvait pas le décompte des Users pour
  déclencher la suppression fournisseur.

## Lot 6 — Workspace Organization

- Le sélecteur existant affiche Organization selon la surface du runtime,
  le flag partagé et les délégations effectives. La sélection de
  l’organisation est explicite pour un délégué multi-organisation et
  indépendante du sélecteur de contexte S3.
- Les panels de quotas, unités et opérations sont partagés avec Admin.
  Les actions fournisseur sont absentes du workspace. Le profil `full`
  monte la surface, le profil `admin` la sépare du plan global, et le
  profil `user` peut l’ajouter explicitement sans monter les routes Admin.
- Validation : 80 tests backend de routes, autorisations et profils, 89
  tests frontend ciblés, TypeScript, ESLint ciblé, documentation stricte
  et contrôles Helm/Compose. Les deux parcours Chromium authentifiés
  Organizations réussissent, dont le passage entre deux organisations,
  la création d’un groupe et le refus d’un accès direct hors grant.
  Le harnais complet garde les trois échecs de référence du lot 4 ;
  cette exécution signale aussi une interruption de `route.fetch` dans
  un scénario Supervision. Les scénarios RGW Umbrella Account et User
  vérifient que le membre obtient le contexte Manager explicitement
  accordé et que la délégation seule ne le donne pas.

### Phases 6a–6e — Consoles au modèle applicatif

- 6a : le workspace Organization reçoit un layout dédié (`OrganizationLayout`,
  motif `AdminLayout`) : navigation par sections (Dashboard, Storage, Members,
  Groups, Activity), sélecteur d'organisation dans l'en-tête (déroulant dès
  deux organisations), fil d'Ariane et états chargement/vide/erreur/refus.
  Les routes deviennent deep-linkables : `/organization` résout la dernière
  organisation sélectionnée puis la première délégation et redirige vers le
  tableau de bord ; `/organization/:organizationId/...` porte le scope dans le
  chemin. Un identifiant hors délégations effectives aboutit à un refus
  explicite, jamais à une donnée d'une autre organisation.
  `ORGANIZATION_PAGE_CONTRACTS` couvre les sept pages du contrat (accounts et
  users restent non routées jusqu'à la phase 6d) ; les contrats de navigation,
  breadcrumbs, snapshot de routes, mappage documentation et la garde
  `RequireOrganizationFeature` sont mis à jour ; les pages plates
  `OrganizationPage` et `OrganizationMembers` sont supprimées. Le backend
  inchangé (périmètre frontend uniquement) ; la page d'activité affiche
  désormais les événements d'audit dès son ouverture.
  Validation : 4 221 tests frontend (649 fichiers), typecheck, lint, et
  parcours e2e Playwright : redirection deep-linkée, sélecteur multi-
  organisations sans organisation non accordée, création de groupe, audit
  d'activité, refus d'un identifiant forgé et responsive 390 px.
- 6b : le tableau de bord du workspace résume chaque allocation (capacité,
  assigné, réservé, disponible, usage mesuré avec son état de couverture),
  signale les allocations en réconciliation — capacité disponible masquée —
  et les opérations en attente matérialisées par la capacité réservée, et
  propose des raccourcis vers Members, Groups et Storage. Le provisioning et
  les quotas restent sur la page Storage ; le tableau de bord reste en
  lecture seule. Réutilisation d'`OrganizationReportSummary`, d'`InlineSummary`
  et des champs quota existants ; aucune nouvelle clé i18n et aucune mutation
  ajoutée. Aucune modification backend : l'API déléguée n'expose pas de liste
  d'opérations, la capacité réservée porte donc l'information.
  Validation : 6 nouveaux tests frontend du tableau de bord, 4 227 tests sur
  650 fichiers, typecheck, lint et contrôle de code mort, parcours e2e
  Playwright (raccourcis du tableau de bord, état vide des allocations).
- 6c : les pages Members et Groups du workspace suivent le modèle liste +
  éditeur des autres pages. Members : liste scopée (nom, statut), détail du
  membre sur `WorkflowPage` avec les droits reçus (directs et hérités de
  groupes) via le nouvel agrégat lecture seule
  `GET /api/organizations/{org}/users/{id}/grants` — scopé serveur par
  `OrganizationDelegationService`, sans secret — et action Disable avec
  step-up. La décision D2 est explicite : « The provider creates and
  re-enables members. », aucune action de création ou réactivation n'est
  exposée. Groups : la liste affiche les membres, le formulaire en ligne est
  extrait dans un éditeur complet (`WorkflowPage`, garde de modifications
  non enregistrées, adhésion en lecture seule pour les groupes gérés par le
  fournisseur) sur les endpoints délégués existants `POST/PUT/DELETE
  /groups`. Six clés i18n ajoutées (en/fr/de/zh). L'équivalent d'agrégat
  côté groupes n'est pas retenu : l'éditeur couvre nom, description et
  membres, et les droits d'un groupe restent visibles depuis l'édition
  d'accès workspace de chaque ressource.
  Validation : test backend d'agrégat positif et négatif (IDs forgés
  inter-organisations, non-membre, organisation non déléguée, lien obsolète
  vers une ressource étrangère exclu), 13 nouveaux tests frontend, typecheck,
  lint, contrôle de code mort et parcours e2e Playwright (éditeur de groupe,
  page Members avec messaging D2, deep link, isolation inter-organisations).
- 6d : les pages RGW Accounts et RGW Users du workspace listent les
  identités natives de façon plate, dérivées des allocations déléguées
  (`detail.allocations[].resources`) : nom, quota, endpoint de l'allocation
  (1:1) et état d'usage au niveau de l'allocation, avec filtre par allocation.
  Aucun endpoint backend ajouté : la dérivation client du détail suffit à
  l'échelle visée (décision MVP du plan, notée ici). Chaque identité expose
  les actions de l'éditeur de ressource existant — nom/description,
  changement de quota (opération 202 avec identifiant de requête idempotent,
  feedback d'état et actualisation, hausse bornée par la capacité disponible
  et bloquée pendant la réconciliation) et accès workspace ; la suppression
  native et la gestion de clés restent des opérations fournisseur. Le CTA de
  provisioning mène au formulaire de la page Storage. Deux nouvelles routes
  deep-linkables et deux entrées de navigation ; deux clés i18n (fr/de/zh).
  Validation : 11 nouveaux tests frontend (liste plate, filtre, états vides,
  CTA conditionnel, retry rapport ; quota dans/au-delà de la capacité,
  réconciliation, opération + actualisation), mise à jour du snapshot de
  routes, de la navigation et du mappage documentation, typecheck, lint,
  contrôle de code mort et parcours e2e Playwright (états vides, CTA, deep
  link des deux pages).

- 6e : la page Admin Organizations suit le modèle liste + éditeur des pages
  Admin existantes (Groups/Users : éditeur in-page en surimpression, pas de
  sous-route — convention confrontée au code). La vue liste affiche nom, état
  et nombre d'allocations ; **New organization** et le bouton **Edit** d'une
  ligne ouvrent l'éditeur pleine page `WorkflowPage` à onglets **General**,
  **Members and administrators** et **Allocations** (garde de modifications
  non enregistrées, back, `SettingsForm`, step-up WebAuthn conservé). Le
  panneau existant `OrganizationPrincipalsPanel` et les panneaux
  `OrganizationAllocationPanel` sont réutilisés tels quels ; aucune nouvelle
  mutation backend. Le comptage d'allocations ajoute un champ lecture seule
  `allocation_count` au modèle de liste fournisseur existant (une requête
  groupée ; l'API déléguée n'est pas touchée). L'organisation sélectionnée
  reste dans l'URL (`?organization_id=`) : deep link et rechargement
  conservés. Trois clés i18n (fr/de/zh). Validation : 1 test backend
  (comptes multi-org 0/1), 10 nouveaux tests frontend (liste multi-org et
  vide, erreurs de chargement, deep link accepté/refusé, création →
  bascule sur l'organisation enregistrée, sauvegarde, suppression confirmée,
  garde dirty, fonctionnalité désactivée), e2e Playwright adapté (liste,
  onglets, retour liste), typecheck, lint, contrôle de code mort et
  documentation stricte.

## Lot 7 — Reporting, alertes et audit

- Les rapports relisent l’historique horaire et les mesures Cost existantes.
  Les collectes de ressources allouées vérifient le propriétaire natif et
  agrègent l’Account plutôt que son User root. L’horodatage, la couverture
  et la fraîcheur sont exposés par allocation et organisation.
- La date d’intégration confirmée au ledger borne la visibilité
  historique. Les estimations incluent les jours complets postérieurs au
  rattachement, agrégés avec les tarifs configurés. Le CSV reprend le
  même périmètre que le rapport.
- `0296_organization_observability` indexe les événements et les
  notifications par organisation. Les alertes réutilisent les préférences
  quota, refusent les destinataires hors périmètre et sont dédupliquées.
  L’audit expose les actions de gouvernance et les transitions de
  réconciliation ; l’inventaire des droits réutilise les provenances
  calculées par le service d’accès effectif.
- Validation : 193 tests SQLite ciblés, 23 PostgreSQL 16, six scénarios
  RGW Umbrella et 62 tests frontend. TypeScript, ESLint ciblé, schéma et
  documentation stricte réussis. Chromium passe les parcours Organizations
  avec rapport et journal d’activité ; le harnais passe 20 scénarios et
  conserve les trois échecs reproduits sur `1766198c5`.

## Lot 8 — Qualification du pilote

- Mise à niveau `0292` → `0296` sur des bases peuplées, avec les liens
  historiques, les credentials et les réglages conservés ; la délégation
  reste désactivée. Le downgrade refuse de supprimer un schéma contenant
  des ressources allouées. Sur SQLite (API de backup SQLite) et PostgreSQL
  16 (dump et restauration), le trousseau d’origine relit les secrets et la
  base restaurée conserve le grant, les 100 octets assignés et les 25 octets
  réservés par une opération incertaine sur 200 octets de capacité.
- Revue des frontières : filtrage avant agrégation des grants, refus des
  références à une autre organisation et des sessions bearer/S3, contrôle
  des accès indirects et de la visibilité des alertes après révocation.
  Les 17 mutations fournisseur sont recensées avec leur garde WebAuthn ;
  les 26 mutations fournisseur et déléguées sont recensées dans le contrôle
  d’audit. Les DTO délégués n’exposent pas de clés ni de credentials Admin
  Ops. La désactivation conserve les restrictions et les quotas.
- Suppression native : le précontrôle refuse les buckets restants, les
  topics d’un Account et un User désormais membre d’un Account. Un refus
  avant la mutation conserve l’affectation du quota sans laisser une
  opération incertaine. Après interruption, RGW doit confirmer l’absence
  de l’identité et, pour un Account, de son root avant libération.
- Les données du pilote, les commandes de qualification et les procédures
  fournisseur sont documentées dans le
  [guide de qualification](../testing/organization-qualification.md), le
  [guide Organizations](/admin/en/platform/organizations/) et les
  [consignes de restauration](/admin/en/operations/backup-restore/).

### Résultats de qualification

- Suite backend standard : 7 430 tests réussis, aucun échec et 25 tests
  conditionnés à un service externe ignorés dans cette exécution. Les
  suites PostgreSQL et RGW du pilote ont été lancées séparément.
- Frontend : 4 207 tests sur 647 fichiers ; `npm run check:ci` et
  `npm run demo:isolation` réussis. Total JavaScript : 5 564 774 octets
  (+50 368 par rapport à `1766198c5`). Le point d’entrée reste à
  2 164 octets et les plafonds du point d’entrée et du plus gros chunk
  restent inchangés. Le plafond global conserve 1 % de marge sur la
  mesure du pilote. Après exclusion de l’administration du pilote de la
  démo publique, 34 tests de routes et navigation ont été rejoués.
- PostgreSQL 16.16 : 10 tests d’intégration et de concurrence SQLite/PG
  réussis ; 31 réussis en incluant les tests ciblés d’administration,
  d’isolation et de ledger. L’upgrade de la base PG peuplée a aussi été
  vérifié indépendamment. Les 20 tests de migrations historiques
  conditionnées à une base isolée passent également, dont 9 cas PostgreSQL.
- RGW : 6 scénarios Umbrella et 5 Squid réussis, dont contrôle natif du
  quota, lecture exacte de 40 TiB, refus de suppression non vide,
  récupération après perte de réponse, suppression vérifiée et maintien
  du contexte S3 explicitement accordé. Le provisioning fournisseur est
  vérifié par l’API authentifiée, y compris le rejeu sans doublon et le
  rejet des champs inconnus. La tentative de quota Account sur Squid ne
  déclenche pas de création.
- Contrôles Helm, Compose, scheduler, schéma, captures documentaires et
  build documentaire strict réussis ; Actionlint, ShellCheck et les
  314 tests des scripts CI réussis.
- Migrations SQLite : 24 tests réussis, dont parité Alembic, conservation
  des grants historiques et refus du downgrade sur une allocation peuplée.
  Les matrices des routes sensibles et d’audit ne signalent aucune
  mutation non classée.
- Harnais Chromium authentifié : 20 réussites et les 3 échecs reproduits
  sur `1766198c5` (composition Ceph Admin et réglages compacts à 390 px en
  clair/sombre). Les deux nouveaux parcours Organizations réussissent.
  Le scénario Browser/Moto, en échec lors d’une exécution, réussit au
  rejeu. Démo statique Chromium : 72 réussites ; les 2 échecs de
  présentation mobile (groupes et préférences) sont aussi reproduits sur
  `1766198c5`. Les 148 scénarios de démo Firefox et WebKit passent dans
  l’image Playwright. Le test de profil réussit sur les trois moteurs et
  vérifie que l’administration fournisseur n’est pas exposée dans la démo.
- Politique de transfert sous Nginx : 27 tests réussis, répartis entre
  Chromium, Firefox et WebKit ; test WebKit sous Vite réussi. Suite
  Browser/Auth avec Moto : 19 réussites au premier
  passage, et un scénario de suppression externe réussi au rejeu CI.

### Limites du pilote

- Umbrella 21.2.0 : Accounts et Users autonomes. Squid 19.2.3 : Users
  autonomes ; les tentatives de quota Account sont refusées avant création.
  Tentacle, les backports RHCS, le multisite et les topologies inconnues
  n’ont pas été qualifiés. Le lab couvre les pertes de réponse injectées
  après mutation ; pas de test de charge ou de panne distribuée en production.
- La suite fonctionnelle Ceph générale (hors scénarios d’allocation) n’a
  pas été exécutée.
- Pas de transfert ou de détachement, ni de révocation automatique des clés
  natives après suspension. La restauration de la base BucketReef n’annule
  pas les mutations intervenues sur RGW après le point de sauvegarde.
- Lots 9 et 10 (fédération) hors périmètre. Aucun commit, push, tag,
  publication ni déploiement de ce pilote.

## Évolution post-pilote — périmètre multisite des allocations

- `0297_allocation_scopes` matérialise le périmètre de chaque allocation
  (`scope_kind` + `scope_key`) : zone autonome pour un endpoint standalone,
  realm pour un endpoint multisite entièrement qualifié (realm + zonegroup +
  zone déclarés ensemble). Le backfill dérive le périmètre de l’endpoint
  canonique référencé ; la contrainte `(organization_id, scope_kind,
  scope_key)` interdit deux allocations sur un même périmètre, y compris via
  deux zones d’un même realm. Les allocations standalone conservent leur
  périmètre zone et la règle plateforme « un endpoint par zone ».
- L’admission (`storage_allocation_backend.py`) résout le périmètre à la
  création et le revalide à la réservation du ledger : la topologie déclarée
  (realm/zonegroup/zone saisis par le fournisseur) fait foi, comme pour le
  switching multisite — BucketReef ne lit plus la configuration multisite RGW
  pour qualifier un endpoint. Les combos partiels (realm sans zonegroup,
  zonegroup sans realm, zone + zonegroup) restent refusés, et deux endpoints
  enregistrés ne peuvent pas déclarer la même zone. Le gate de release
  (quotas de compte) lit l’en-tête `Server` de RGW, sans capacité
  supplémentaire ; la confirmation native de l’identité allouée reste
  effectuée à chaque opération de quota. Les chemins d’exécution gardent
  l’endpoint référencé comme canonique : une seule copie logique des
  identités répliquées est comptabilisée.
- Les gardes sont inchangées : l’identité reste fail-closed sur
  l’identifiant seul ; les coordonnées realm/zonegroup/zone demeurent
  immuables tant qu’une allocation référence l’endpoint.
- L’interface fournisseur liste les deux formes admissibles avec leur
  périmètre, désactive les périmètres déjà alloués à l’organisation et
  explique l’absence d’endpoint admissible. Trois clés i18n (fr/de/zh).
- Ergonomie de suite : le formulaire d’endpoint remplace l’interrupteur
  « Activer le changement d’endpoint multisite » par un choix explicite de
  topologie Ceph (aucune topologie déclarée / zone autonome / membre
  multisite) — même payload soumis, validation backend inchangée, choix
  reconstruit depuis les identités stockées. Le menu d’allocation liste
  désormais tous les endpoints Ceph : les non admissibles y restent
  visibles, désactivés avec la raison (« Aucune topologie déclarée »,
  « Identité partielle ») ; deux clés i18n supplémentaires (fr/de/zh).
- Le scénario fonctionnel
  `tests_ceph_functional/test_multisite_allocation_flow.py` qualified le
  périmètre realm sur un lab RGW multisite (unicité par realm ; cycle
  provision/quota/suppression via l’endpoint canonique). La qualification
  live de la réplication des quotas sur zones non-master reste un gate avant
  tout élargissement de release.
- Validation : suite backend complète 7 441 réussis / 17 ignorés ; suite
  frontend complète 663 fichiers / 4 332 tests ; tests ciblés (allocation,
  migration 0297, chaîne Alembic complète, gate de release, doc de schéma
  régénérée), typecheck, lint, code mort, build et budgets réussis.

## Réalignement du workspace délégué sur les modèles Admin

- Lot backend : création locale de membre déléguée (`DelegatedMemberCreate` :
  e-mail, nom optionnel, mot de passe initial ; rôle figé `ui_user`, aucune
  association, unicité globale de l’e-mail, politique de mot de passe, unité
  DB rejouable unique, audit `organization_member_create`) et champs étendus
  de provisionnement (`email`, `quota_max_objects` transmis au ledger). Tests
  dédiés (création à rôle fixe, propagation des champs étendus).
- Lot frontend (mutualisation) : `usageStateLabel` déplacé de
  `OrganizationAllocationPanel` vers `OrganizationFields`, réutilisé par les
  pages déléguées.
- Lot frontend (RGW) : les pages RGW Accounts/Users deviennent des inventaires
  DataTable (nom, identifiant RGW, endpoint, quota, état d’usage honnête,
  recherche client, filtre par allocation) avec création depuis la page —
  dialog allocation/nom/description/e-mail de contact/quota de stockage/quota
  d’objets, opération de ledger suivie et actualisation d’état. L’éditeur de
  ressource devient une `WorkflowPage` à sections (détails, quota, accès
  workspace, suppression confirmée). Décision notée : `DelegatedProvision`
  exclut volontairement le champ `uid` — le service de provisioning remplace
  toujours l’UID du user S3 par l’UID managé et le modèle `extra="forbid"`
  rejetterait toute autre valeur.
- Lot frontend (Allocation) : la page Storage devient **Allocation**, en
  lecture seule (panneau partagé en mode `readOnly` : pas d’édition de quota,
  pas de provisioning) ; le contrat de route, la navigation, le tableau de
  bord, le snapshot de routes et les liens de documentation sont renommés.
- Lot frontend (Members) : liste DataTable (identité partagée, e-mail,
  statut) + dialog de création locale (e-mail, nom affiché, mot de passe
  initial avec l’indice « Au moins 12 caractères. »). La décision D2 est
  révisée : la création est déléguée (membre local `ui_user` uniquement), la
  réactivation reste fournisseur seul — la note d’écran devient « The provider
  re-enables inactive members. ». Le détail membre reste vue + désactivation +
  droits reçus.
- Lot frontend (Groups) : liste DataTable (identité de groupe, description,
  membres, actions Edit/Delete protégées pour les groupes gérés par le
  fournisseur) ; la pile d’avatars admin (`AssociationPrincipalStack`) est
  écartée car elle lie vers des éditeurs Admin — hors périmètre délégué.
- Lot frontend (Activity) : le journal d’audit devient une table DataTable
  (date, acteur, identifiant d’action brut, badge de statut avec l’état de
  ledger précédent, références, delta d’octets honnête), en conservant les
  filtres serveur (allocation, statut), la recherche client et le curseur du
  ledger. La section « Effective access audit » et la fonction cliente
  `listOrganizationEffectiveAccess` sont supprimées (l’endpoint backend
  fournisseur reste inchangé).
- Documentation : guide Organizations révisé (navigation, Allocation en
  lecture seule, création locale de membre, création RGW depuis la page,
  capacités déléguées, journal d’audit, onboarding et suppression), surface
  `/organization` mise à jour dans `workspace-surfaces.md`.
- Validation : suite frontend complète (666 fichiers, 4 385 tests), typecheck,
  ESLint ciblé, contrôle de code mort ; suite backend ciblée sur les routes
  et services d’organisations.
