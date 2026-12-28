# Délégation multi-organisation — audit du lot 0

- **Statut :** audit terminé, décisions à valider avant le lot 1.
- **Base examinée :** `wip-organizations-and-delegation`, `1766198c5`.
- **Source :** [plan d’implémentation](bucketreef-organization-implementation-plan.md).

## Conclusion

Le modèle est compatible avec BucketReef : une organisation délimite
l’administration dans l’application, une allocation plafonne les quotas
logiques, et Ceph RGW reste responsable de l’application des quotas et des
droits S3/IAM. Conserver une appartenance facultative et unique par utilisateur
ou groupe, des délégations explicites indépendantes du rôle UI global, et les
associations Manager, Portal et Browser actuelles.

Trois conditions doivent précéder l’ouverture à un client :

1. **Filtrer les sources de droits avant agrégation.** Le groupe système
   `All Users` est attribué implicitement par `EffectiveAccessLoader`. Le
   contrôle des seules écritures de `UserUiGroup` laisse donc subsister des
   droits globaux hérités. OpenStack et les destinataires des alertes suivent
   aussi des chemins propres.
2. **Couvrir toutes les mutations du quota natif.** Les éditeurs Admin,
   les opérations Ceph Admin et les demandes de quota approuvées dans Portal
   n’entrent pas par une seule route. Une suppression locale sans suppression
   RGW ne libère pas la capacité d’une ressource encore en service.
3. **Identifier le propriétaire RGW sans ambiguïté.** `StorageEndpoint.id` et
   l’URL ne dédupliquent pas les alias. Un RGW User membre d’un Account relève du
   quota du compte, même s’il est représenté comme utilisateur dans un
   inventaire. Refuser les rattachements dont le périmètre, le type ou le quota
   effectif ne peuvent pas être prouvés.

## Cartographie des points d’intégration

Les chemins backend ci-dessous sont relatifs à `backend/app/`.

| Domaine | Code à réutiliser et incidence |
| --- | --- |
| Identités et groupes UI | `db/user.py`, `db/ui_group.py`, `db/ui_principal_access.py`, `models/user.py` et `core/domain_enums.py`. `User.email` et `UiGroup.name` sont aujourd’hui uniques à l’échelle de l’instance. Les routes `routers/admin/users.py` et `routers/admin/groups.py` disposent déjà de validations, d’une protection des privilèges et du step-up. Réutiliser `services/user_provisioning_service.py`, `user_update_service.py`, `user_associations_service.py` et `ui_groups_service.py` pour les écritures autorisées, avec une commande déléguée à champs limités. Le contrat global `UserCreate` exige un mot de passe ; il ne constitue pas un parcours d’invitation. |
| Ressources, clés et liens natifs | `db/s3_account.py` (`S3Account`, `UserS3Account`, `AccountIAMUser`), `db/s3_user.py` (`S3User`, `UserS3User`) et liens `UiGroupS3Account`/`UiGroupS3User` dans `db/ui_group.py`. Les services `s3_account_associations_service.py`, `s3_user_associations_service.py`, `portal_role_sync.py` et `personal_key_service.py` couvrent des écritures et projections existantes. Garder les axes de grant indépendants et les sémantiques champ omis/`null`, y compris quand une surface est masquée. `db/s3_connection.py` sert aussi aux accès personnels gérés ; ne pas assimiler ces projections d’une ressource native aux connexions privées manuelles. Les secrets natifs sont chiffrés dans les modèles existants. |
| Droits et exécution | `services/effective_access_loader.py` charge les sources directes, héritées et implicites ; `effective_access_service.py` les agrège et `execution_context_catalog_service.py` fournit le catalogue. `routers/execution_contexts.py` et `routers/dependencies_internal/{execution_context,workspace_context,portal_access,feature_gates}.py` déterminent les contextes exacts et les surfaces ; préserver `S3ExecutionContext` et l’identité d’exécution existante. `services/bucket_migration/{persistence,execution_control}.py` revalide le créateur et les deux contextes au démarrage et pendant l’exécution. |
| Contrôles hors résolveur commun | `routers/dependencies_internal/auth_session.py` distingue session UI, session S3, bearer et rôles globaux. `routers/auth_s3.py` et `dependencies_internal/session_execution_context.py` suivent la branche `S3Session`, liée aux clés et non à un `User`. `routers/openstack.py` et `services/openstack_access_policy.py` résolvent des grants et le groupe système séparément. `routers/connections.py` expose les connexions propriétaires et les accès natifs gérés. Contrôler chaque entrée de ces familles ; filtrer le seul catalogue ne protège ni l’exécution ni les endpoints indépendants. |
| Authentification et révocation | `routers/{auth_local,auth_ldap,auth_oidc,auth_identity_link,auth_api_tokens}.py`, `services/{external_identity_user_service,external_identity_link_service,admin_ldap_user_import_service,auth_session_service,api_token_service,identity_security_policy}.py`, `db/{auth_security,api_token,session}.py`. Liaison OIDC/LDAP par sujet du fournisseur et politiques existantes ; ne pas rattacher sur la base de l’e-mail, du domaine ou d’un claim de groupe. Réutiliser la session UI, CSRF, MFA/step-up et la révocation de sessions pour désactivation/changement de périmètre. Une révocation de délégation doit être effective à la requête suivante, puis aux points de revalidation des opérations longues. |
| Topologie et capacités RGW | `db/storage_endpoint.py` conserve la clé de déploiement, l’URL et les metadata realm/zonegroup. `services/rgw_multisite_endpoints.py` compare realm et zonegroup pour sélectionner un endpoint d’exécution compatible ; ce n’est pas un inventaire exhaustif des alias. Réutiliser `utils/rgw_identifiers.py`, les vérifications identité/tenant de `utils/rgw_payloads.py`, `services/rgw_endpoint_clients.py` et les vérifications de permissions de `storage_endpoint_admin_permissions.py`. Les identités Admin Ops, supervision/runtime et Ceph Admin conservent leurs responsabilités. |
| Lecture, reporting et audit | `services/{user_query_service,ui_group_query_service,s3_account_query_service,s3_user_query_service}.py` et les pickers Admin illustrent recherche et pagination. `admin_usage_stats_scope_service.py`, `usage_history_service.py`, `quota_monitoring_service.py`, `quota_alert_recipients_service.py`, `cost_collection_service.py` et `cost_query_service.py` fournissent les données existantes par ressource. `access_audit_service.py` et `audit_service.py` répondent respectivement aux droits effectifs et à l’audit de gouvernance. Appliquer le périmètre avant recherche, compteurs, pagination, exports et notification, y compris les destinataires dérivés de liens directs/groupes. |
| Interface et profils | Réutiliser les champs et sélecteurs `frontend/src/features/admin/{AdminQuotaFields,AdminAssociationPicker,AccountAccessRoleSelectors,RgwUserWorkspaceAccess}.tsx` avec des options déjà filtrées côté serveur. Les pages complètes, notamment `AdminAccountEditor.tsx`, appellent directement les API Admin : mutualiser les champs et modèles de formulaire plutôt que les monter tels quels. Relier la navigation à `frontend/src/{router.tsx,routerGuards.tsx}`, `utils/workspaces.ts`, `components/EnvironmentSwitcher.tsx` et `api/appSettings.ts`. Aucun nouveau contexte d’exécution S3 pour Organization. |

### Registre des chemins de mutation RGW

| Entrée actuelle | Traitement requis pour une ressource allouée |
| --- | --- |
| `/api/admin/accounts` et `/api/admin/s3-users` : création, import, patch et suppression | Réutiliser `services/s3_{account,user}_provisioning_service.py`, `s3_{account,user}_import_service.py`, `s3_{account,user}_update_service.py`, `s3_{account,user}_rgw_settings_service.py` et `s3_{account,user}_deletion_service.py`. Les imports peuvent créer des clés ; le rattachement d’une ressource **déjà gérée** doit utiliser sa ligne existante, contrôler ses liens et sa configuration RGW, sans passer par un nouvel import. Le chemin de suppression locale seul doit être refusé pour une cible allouée dans le MVP. |
| `/api/admin/portal-requests/{request_id}/approve` | `services/portal_requests_service.py::_execute_quota_change` appelle directement `S3AccountRgwSettingsService.set_quota`. Soumettre la mutation au même contrôle d’allocation ou refuser explicitement ce type d’approbation pour une ressource allouée jusqu’à son intégration. Examiner aussi les demandes qui modifient les collaborateurs ou les réglages Portal. |
| `/api/ceph-admin/endpoints/{endpoint_id}` : création/config de comptes et users, suppressions Admin Ops | `routers/ceph_admin/{account_profiles,user_profiles,identity_admin_ops}.py` et `services/ceph_admin_{account,user}_profile_service.py` ciblent des identifiants RGW, sans exiger la présence d’une ligne BucketReef. Résoudre chaque cible dans le périmètre canonique. Pour le MVP, bloquer ici les mutations d’identité et des quotas agrégés sur les cibles allouées et renvoyer le fournisseur vers le workflow contrôlé ; conserver le comportement des cibles non allouées. Vérifier également l’impact de `bucket_admin_ops.py` (changement de propriétaire) et des modifications/remplacements d’endpoints. |
| Provisioning guidé et opérations transverses | `services/onboarding_setup_service.py` appelle `ensure_provisioned_account` et peut réutiliser un compte existant : réserver ce workflow à ses ressources globales. La réconciliation doit traiter `radosgw-admin`, les autres clients Admin Ops et les écarts externes comme des écritures hors application. Les quotas **par bucket** (`services/bucket_quota_service.py`, routes Manager et Ceph Admin) ne sont pas les plafonds agrégés Account/User. |

## Décisions proposées

### D1 — Associer l’organisation aux droits existants

- Conserver `User`/`UiGroup` à organisation nullable et les contraintes
  globales d’e-mail et de nom. Pas de backfill ni d’organisation par défaut.
  Pour un membre, filtrer `All Users`, les groupes globaux et les liens hors
  périmètre **avant** agrégation, y compris les grants de fonctionnalités.
  Laisser les droits historiques des identités et ressources globales
  exactement comme aujourd’hui. `NULL` ne confère aucune délégation.
- Stocker des grants Organization directs et par groupe. Les groupes
  délégataires appartiennent à leur organisation ; les intervenants globaux
  reçoivent un grant direct du fournisseur sur chaque organisation. Dans le
  MVP, aucun grant de données global-vers-organisation : l’intervention d’un
  délégué global reste administrative. Un fournisseur conserve ses propres
  surfaces privilégiées selon ses droits courants.
- Valider en écriture et en lecture, avant de charger des credentials.
  Distinguer « peut administrer » et « peut transmettre ce grant ». Proposer
  pour le pilote une liste fermée de grants natifs déléguables : Manager
  `account_administrator`/`manager_access`, Portal `portal_user` ou
  `portal_manager`, Browser personnel ou `portal` selon la ressource et les
  gates existants. Réserver Browser `account_root`/`shared_key`, le grant
  explicite Manager Browser et les réglages qui étendent ces accès au
  fournisseur. Documenter que Manager Account s’exécute déjà avec l’identité
  root du compte et que `portal_manager` a accès aux espaces du compte.
  Autoriser l’auto-attribution uniquement dans cette même liste, avec
  step-up et audit.

| Acteur | Console Organization et cibles | Manager / Portal / Browser et surfaces globales |
| --- | --- | --- |
| Admin fournisseur | Création des organisations, allocations et grants de délégation ; validation des rattachements, corrections et opérations privilégiées | Droits actuels de plateforme ; le rôle ne crée pas de grant S3 implicite |
| Délégué global A/B | Actions permises sur A et B, sélection explicite, aucun accès administratif à C | Droits historiques sur les ressources globales ; aucun accès S3 à A/B par délégation seule |
| Organization Admin A | Actions permises sur ressources, membres et groupes de A ; aucun compte global ni plafond fournisseur modifiable | Même contrat d’accès natif qu’un membre A ; pas d’Admin/Ceph Admin/Storage Ops |
| Membre A sans délégation | Aucun accès à la console ; aucun grant par simple appartenance | Contextes natifs de A selon ses grants, les capacités et les gates existants |
| Utilisateur global ordinaire / session S3 / bearer | Aucun accès à la console ; ni session S3 ni bearer sur l’API déléguée | Comportement des ressources globales préservé ; une session S3 ne se transforme pas en identité UI |

### D2 — Borner le pilote et le rattachement

- Créer/rattacher les identités UI côté fournisseur par les parcours
  existants. Le délégué gère les groupes, grants et la désactivation de
  membres déjà rattachés. Reporter l’invitation autonome et la délégation des
  opérations de mot de passe, MFA, liaison d’identité et réactivation.
  Laisser les identités JIT non rattachées, sans auto-adhésion ; les identités
  déjà liées peuvent continuer à s’authentifier selon le contrat actuel.
- Avant tout rattachement, produire un aperçu et refuser si droits,
  groupes, associations privilégiées, clés personnelles à régulariser,
  partages, demandes Portal ou jobs incompatibles. Pas de transfert entre
  organisations ni de détachement libre dans le MVP. Revalider sous verrou
  au moment de publier le rattachement ; aucune modification implicite de
  l’identité Ceph ni des données.
- Pour les membres, exclure du pilote les connexions privées manuelles et
  partagées, OpenStack et les opérations cross-contextes (y compris jobs)
  tant que leurs contrats ne sont pas qualifiés. Garder les accès personnels
  gérés sous leur ressource native. Restreindre les candidats et les grants
  Portal à l’organisation. Désactiver les nouveaux liens publics Portal pour
  les ressources allouées jusqu’à décision ; les liens existants s’exécutent
  via un téléchargement sans session, donc les inventorier et traiter avant
  rattachement. Vérifier aussi STS et URLs présignées : les jetons ou clés
  déjà délivrés ont leurs propres règles RGW et d’expiration.
- Le login par clé S3 est un contrat distinct des identités UI. Garder
  inchangés les logins historiques des ressources globales ; ne pas autoriser
  de session S3 BucketReef pour une ressource allouée si la cible n’est pas
  identifiée et la politique de session qualifiée. `S3Session` ne persiste pas
  l’endpoint de login ; examiner aussi les sessions déjà émises et la
  sélection d’endpoint à l’exécution. L’interrupteur actuel
  `allow_login_access_keys` est partagé par l’installation. Si l’isolation ne
  peut pas être prouvée, n’admettre le pilote que sur une installation où le
  login S3 est déjà désactivé, ou différer son admission. Les clients S3
  externes restent gouvernés par RGW.

### D3 — Budget durable adossé aux quotas natifs

- Limiter le pilote aux backends Ceph explicitement approuvés, avec un
  seul endpoint de gestion canonique par périmètre et une correspondance
  explicite des alias autorisés. Refuser une topologie inconnue ou multisite
  non qualifiée. Identifier un Account par son ID RGW vérifié (unicité locale
  déjà globale) et un User autonome par périmètre, tenant normalisé et UID
  canonique vérifié. Confirmer l’absence de compte parent côté RGW : le
  contrôle d’identité de `S3UserImportService._load_remote_user` vérifie
  UID/tenant, pas le caractère autonome. Bloquer les conversions en membres
  d’Account et les changements de backend des ressources allouées au MVP.
- En lot 1, ajouter seulement les entités, grants, rattachements nullables,
  FK restrictives et index utiles. Déduire l’organisation d’une ressource
  depuis son allocation. Reprendre `UTCDateTime` pour les dates. En lot 3,
  conserver une attribution confirmée par ressource, et une intention durable
  par mutation avec identifiant stable, état et écart à réserver ; ne pas
  reprendre le dernier échantillon de supervision comme source du budget.
- Sérialiser les engagements par allocation et les mutations concurrentes sur
  la même ressource. Réserver et valider l’intention en transaction locale,
  appeler RGW **hors transaction**, relire le quota natif, puis finaliser en
  transaction après revalidation. Utiliser `SELECT ... FOR UPDATE` sur
  PostgreSQL et `core/db_transactions.py` sur SQLite pour les unités DB
  rejouables uniquement. Les intents d’import et états de suppression
  (`db/s3_account.py`, `db/s3_user.py`) sont des exemples de checkpoints ;
  `services/operation_lease_service.py` peut coordonner la réconciliation,
  mais un lease expiré ne libère pas un engagement.
- Pour un quota de taille, distinguer activé, absent, inconnu, illimité et
  valeur exacte. Réutiliser `utils/quota_stats.py` (extracteurs d’état,
  conversion octets/KiB), `services/rgw_quota_update.py` et les clients
  `rgw_admin_accounts.py`/`rgw_admin_users.py` ; les extracteurs de limites
  destinés à l’affichage ne suffisent pas à prouver un quota activé.
  Exiger un plafond strictement positif au pilote, tester zéro et les valeurs
  négatives, préserver les limites individuelles en objets, refuser une baisse
  sous usage connu ou non vérifiable. Aucun nouvel accès publié avant la
  vérification du quota, et aucun secret dans l’intention ou dans l’audit.
  Ni timeout, HTTP ambigu, drift, réduction en cours ou suppression locale
  ne libèrent de capacité. Une autorisation révoquée interdit une nouvelle
  mutation, mais l’état d’un effet déjà parti doit être réconcilié.
- Référence : [Ceph Squid Accounts](https://docs.ceph.com/en/squid/radosgw/account/)
  et [Admin Ops quotas](https://docs.ceph.com/en/squid/radosgw/adminops/#quotas).
  BucketReef documente `accounts=write` à partir de Squid **19.2.3** ; tester
  aussi `accounts=read`, `users=read,write`, les réponses `not_implemented`,
  la relecture et l’application réelle sur les versions Squid/RHCS retenues.
  La version annoncée seule ne prouve ni un backport RHCS ni les permissions
  de l’identité technique. Voir [configuration Ceph RGW](/admin/en/storage/backends/ceph-rgw/).

### D4 — Exposer progressivement, sans nouveau moteur de permissions

- Réutiliser la séparation actuelle entre setting partagé et montage des
  routes dans `backend/app/main.py`, `core/runtime_surfaces.py`,
  `models/runtime_surfaces.py`, `routers/settings.py`,
  `services/app_settings_service.py` et `models/deployment_configuration.py`.
  Le profil `user` impose aujourd’hui exactement `browser,manager,portal`
  dans le backend et dans le Helm `_helpers.tpl`. Proposer une extension
  explicite et optionnelle à `organization`, sans changer les listes par
  défaut ni ouvrir les routeurs globaux. Aligner `compose*.yaml`,
  `deploy/bundle`, `deploy/helm/bucketreef` et les règles ingress/proxy.
- Établir trois vérifications distinctes : surface montée, fonctionnalité
  active, grant effectif. Utiliser des DTO à champs autorisés et un routeur
  délégué à session UI, sans bearer ni accès à `/internal`. Mutualiser les
  primitives `require_recent_mfa` et `require_recent_primary_auth` ; le
  helper `require_admin_sensitive_action` exige un rôle global, donc ne
  convient pas aux délégués. Valider la politique de step-up de ces derniers
  avant d’exposer les mutations. Feature off
  ferme la délégation, mais maintient l’isolation, les quotas et la
  régularisation fournisseur. Dès qu’il existe des rattachements, revenir à
  une version sans ces gardes ne constitue pas un rollback sûr.
- Au lot 7, réutiliser `routers/internal/{quota_monitor,usage_history,cost_collect}.py`,
  `ops/cron/` et les CronJobs correspondants. Conserver les collectes
  internes ; appliquer le périmètre aux restitutions et destinataires.
  Pour le pilote, exposer l’historique à partir du rattachement vérifié
  (historique antérieur fournisseur uniquement), conserver la portée au
  moment d’une mutation d’audit, indiquer données manquantes et fraîcheur.
  Les alertes fournisseur globales restent privilégiées, et l’audit
  applicatif reste limité au plan de contrôle.

## Dépendances et critères de passage

```text
0 décisions validées → 1 schéma inerte → 2 isolation vérifiée
   → 3 quotas, intents et chemins d’écriture fermés/contrôlés
   → 4 mise en service fournisseur → 5 API déléguée → 6 workspace
   → 7 reporting cloisonné → 8 qualification/pilote → 9–10 fédération
```

Le lot 2 doit prouver l’isolation de `All Users`, des groupes, des contextes
hors MVP, des accès directs et des tâches existantes, avec feature activée puis
désactivée. Le lot 3 doit prouver les limites réelles sur SQLite et PostgreSQL en
concurrence, les reprises avant/après effet possible, la non-libération sur
suppression locale, et les chemins Portal/Ceph Admin. Lot 8 : relecture RGW,
écriture S3 au seuil, drift et récupération sur un lab, ancienne base sans
organisation, profil client sans routes privilégiées, vérification UI
authentifiée et validation Helm/Compose. Réutiliser la
[matrice du plan](bucketreef-organization-implementation-plan.md#5-matrice-minimale-de-qualification-du-mvp)
en ajoutant ces cas.

**Arbitrages à approuver :** D1, liste des grants et limites des délégués
globaux ; D2, création des identités côté fournisseur et exclusions du
pilote ; D3, backend canonique, quota strictement positif et blocage
Ceph Admin sur cibles allouées ; D4, opt-in explicite de la surface et
périmètre historique. Ces décisions conditionnent les lots suivants.

## Validation de référence

- Alembic : une seule tête, `0292_access_key_expiration_state`. Montée à
  cette révision réussie sur des bases neuves SQLite et PostgreSQL 16.
- Backend SQLite : 663 tests existants réussis, sur groupes, droits, contextes,
  sessions et identités, Portal, quotas, transactions, migrations, création
  Ceph Admin, provisioning guidé et configuration de déploiement.
  Avertissement de dépréciation Starlette/AnyIO ; aucun échec observé.
- PostgreSQL 16 : 8 tests existants réussis (`backend/tests_postgresql`),
  dont initialisation concurrente, migrations et configuration.
- Frontend : 58 tests Vitest réussis sur les profils, les gardes Manager,
  les workspaces, les sélecteurs d’accès et les formulaires de quota.
- Ceph RGW : vérification du code et des contrats documentés uniquement ;
  aucun lab configuré ni test réel sur Squid/RHCS dans cet audit.
