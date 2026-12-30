<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue';
import {
  approvePendingMember,
  createDivisionJoinQr,
  createMember,
  createMemberInvite,
  deactivateMember,
  fetchDivisions,
  fetchMembers,
  fetchPendingMembers,
  reactivateMember,
  rejectPendingMember,
  updateMember,
  type Division,
  type DivisionRole,
  type MemberDetail,
  type MemberDivisionAssignment,
  type MemberStatus,
} from '../api/members';
import CsvImportModal from '../components/CsvImportModal.vue';
import HelpTooltip from '../components/HelpTooltip.vue';
import QrPosterModal, { type QrPosterKind } from '../components/QrPosterModal.vue';
import { useAuthStore } from '../stores/auth';

const STATUS_BADGE_MAP: Record<
  MemberStatus,
  { label: string; badgeClass: string }
> = {
  ACTIVE: {
    label: 'Aktiv',
    badgeClass: 'bg-emerald-100 text-emerald-800',
  },
  PENDING_APPROVAL: {
    label: 'Freigabe offen',
    badgeClass: 'bg-amber-100 text-amber-800',
  },
  SUSPENDED: {
    label: 'Gesperrt',
    badgeClass: 'bg-rose-100 text-rose-800',
  },
  LEFT: {
    label: 'Ausgetreten',
    badgeClass: 'bg-slate-100 text-slate-700',
  },
};

const ROLE_LABELS: Record<DivisionRole, string> = {
  board: 'Vorstand',
  division_head: 'Abteilungsleiter',
  coach: 'Trainer',
  member: 'Mitglied',
};

const authStore = useAuthStore();

const divisions = ref<Division[]>([]);
const members = ref<MemberDetail[]>([]);
const pendingMembers = ref<MemberDetail[]>([]);

const loadingInitial = ref(false);
const loadingLists = ref(false);
const loadError = ref<string | null>(null);
const actionSuccess = ref<string | null>(null);
const actionError = ref<string | null>(null);

// Filter state
const filterDivisionId = ref('');
const filterStatus = ref<MemberStatus | ''>('');
const filterSearch = ref('');

// Direct member creation drawer/panel
const createOpen = ref(false);
const creatingMember = ref(false);
const createFormError = ref<string | null>(null);
const createForm = reactive<{
  display_name: string;
  email: string;
  external_id: string;
  assignments: MemberDivisionAssignment[];
}>({
  display_name: '',
  email: '',
  external_id: '',
  assignments: [{ division_id: '', role: 'member' }],
});

// Approval / Rejection state
const approvingId = ref<string | null>(null);
const rejectingTargetId = ref<string | null>(null);
const rejectReason = ref('');
const rejectingId = ref<string | null>(null);
const lastApprovedInvite = ref<{
  memberName: string;
  joinUrl: string;
  expiresAt: string;
} | null>(null);

// Row invite / division QR loading
const invitingMemberId = ref<string | null>(null);
const generatingDivisionQr = ref(false);

// Deactivation dialog state (Board/Admin only)
const deactivateModal = reactive<{
  open: boolean;
  member: MemberDetail | null;
  status: 'SUSPENDED' | 'LEFT';
  reason: string;
  submitting: boolean;
  error: string | null;
}>({
  open: false,
  member: null,
  status: 'SUSPENDED',
  reason: '',
  submitting: false,
  error: null,
});

// Reactivation dialog state (Board/Admin only)
const reactivateModal = reactive<{
  open: boolean;
  member: MemberDetail | null;
  reason: string;
  submitting: boolean;
  error: string | null;
}>({
  open: false,
  member: null,
  reason: '',
  submitting: false,
  error: null,
});

// Edit Member & Roles dialog state (hierarchical RBAC)
const editModal = reactive<{
  open: boolean;
  member: MemberDetail | null;
  display_name: string;
  email: string;
  external_id: string;
  editableAssignments: MemberDivisionAssignment[];
  readonlyForeignDivisions: MemberDetail['divisions'];
  submitting: boolean;
  error: string | null;
}>({
  open: false,
  member: null,
  display_name: '',
  email: '',
  external_id: '',
  editableAssignments: [],
  readonlyForeignDivisions: [],
  submitting: false,
  error: null,
});

// CSV import modal state (Board/Admin only)
const csvModalOpen = ref(false);

// QR poster modal state
const qrModal = reactive<{
  open: boolean;
  title: string;
  subtitle: string | null;
  joinUrl: string;
  expiresAt: string | null;
  kind: QrPosterKind;
}>({
  open: false,
  title: '',
  subtitle: null,
  joinUrl: '',
  expiresAt: null,
  kind: 'personal',
});

const headDivisionIds = computed(() => {
  const ids = new Set<string>();
  for (const division of authStore.user?.divisions ?? []) {
    if (division.role === 'division_head') {
      ids.add(division.division_id);
    }
  }
  return ids;
});

const managedDivisionIds = computed(() => {
  const ids = new Set<string>();
  for (const division of authStore.user?.divisions ?? []) {
    if (division.role === 'division_head' || division.role === 'coach') {
      ids.add(division.division_id);
    }
  }
  return ids;
});

const manageableDivisions = computed<Division[]>(() => {
  if (authStore.isBoard) {
    return divisions.value;
  }
  return divisions.value.filter((division) => managedDivisionIds.value.has(division.id));
});

function roleOptionsForDivision(
  divisionId: string,
): ReadonlyArray<{ value: DivisionRole; label: string }> {
  if (authStore.isBoard) {
    return [
      { value: 'member', label: 'Mitglied' },
      { value: 'coach', label: 'Trainer' },
      { value: 'division_head', label: 'Abteilungsleiter' },
      { value: 'board', label: 'Vorstand' },
    ];
  }
  if (
    headDivisionIds.value.has(divisionId) ||
    (!divisionId && authStore.isDivisionHead)
  ) {
    return [
      { value: 'member', label: 'Mitglied' },
      { value: 'coach', label: 'Trainer' },
    ];
  }
  return [{ value: 'member', label: 'Mitglied' }];
}

function handleAssignmentDivisionChange(assignment: MemberDivisionAssignment): void {
  const allowed = roleOptionsForDivision(assignment.division_id).map((opt) => opt.value);
  if (!allowed.includes(assignment.role)) {
    assignment.role = 'member';
  }
}

function canEditMember(member: MemberDetail): boolean {
  if (authStore.isBoard) {
    return true;
  }
  if (member.is_system_admin) {
    return false;
  }
  const hasPrivilegedRole = member.divisions.some(
    (div) => div.role === 'board' || div.role === 'division_head',
  );
  if (hasPrivilegedRole) {
    return false;
  }
  const hasUnmanagedCoachRole = member.divisions.some(
    (div) => div.role === 'coach' && !headDivisionIds.value.has(div.division_id),
  );
  if (hasUnmanagedCoachRole) {
    return false;
  }
  return member.divisions.some((div) => managedDivisionIds.value.has(div.division_id));
}

const activeDivisionForQr = computed<Division | null>(() => {
  if (filterDivisionId.value) {
    return (
      manageableDivisions.value.find((div) => div.id === filterDivisionId.value) ??
      manageableDivisions.value[0] ??
      null
    );
  }
  return manageableDivisions.value[0] ?? null;
});

function formatDateTime(isoValue: string): string {
  const parsed = new Date(isoValue);
  if (Number.isNaN(parsed.getTime())) {
    return isoValue;
  }
  return parsed.toLocaleString('de-DE', {
    dateStyle: 'medium',
    timeStyle: 'short',
  });
}

function resetCreateForm(): void {
  createForm.display_name = '';
  createForm.email = '';
  createForm.external_id = '';
  createForm.assignments = [
    {
      division_id: filterDivisionId.value || manageableDivisions.value[0]?.id || '',
      role: 'member',
    },
  ];
  createFormError.value = null;
}

function toggleCreatePanel(): void {
  createOpen.value = !createOpen.value;
  if (createOpen.value && !createForm.assignments[0]?.division_id) {
    resetCreateForm();
  }
}

function addAssignmentRow(): void {
  const assignedIds = new Set(createForm.assignments.map((item) => item.division_id));
  const nextDivision = manageableDivisions.value.find((div) => !assignedIds.has(div.id));
  createForm.assignments.push({
    division_id: nextDivision?.id ?? '',
    role: 'member',
  });
}

function removeAssignmentRow(index: number): void {
  if (createForm.assignments.length <= 1) {
    return;
  }
  createForm.assignments.splice(index, 1);
}

async function loadMembersAndPending(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    loadError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  loadingLists.value = true;
  loadError.value = null;

  try {
    const divisionParam = filterDivisionId.value || null;
    const [loadedMembers, loadedPending] = await Promise.all([
      fetchMembers(token, {
        division_id: divisionParam,
        status: filterStatus.value || null,
        search: filterSearch.value.trim() || null,
      }),
      fetchPendingMembers(token, divisionParam),
    ]);
    members.value = loadedMembers;
    pendingMembers.value = loadedPending;
  } catch (err) {
    loadError.value =
      err instanceof Error ? err.message : 'Mitgliederdaten konnten nicht geladen werden.';
  } finally {
    loadingLists.value = false;
  }
}

async function loadInitialData(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    loadError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  loadingInitial.value = true;
  loadError.value = null;

  try {
    divisions.value = await fetchDivisions(token);
    resetCreateForm();
    await loadMembersAndPending();
  } catch (err) {
    loadError.value =
      err instanceof Error ? err.message : 'Mitgliederverwaltung konnte nicht geladen werden.';
  } finally {
    loadingInitial.value = false;
  }
}

async function handleCreateMember(): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    createFormError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  createFormError.value = null;
  actionSuccess.value = null;
  actionError.value = null;

  const displayName = createForm.display_name.trim();
  const email = createForm.email.trim();
  if (!displayName) {
    createFormError.value = 'Der Anzeigename darf nicht leer sein.';
    return;
  }
  if (!email) {
    createFormError.value = 'Die E-Mail-Adresse darf nicht leer sein.';
    return;
  }

  const validAssignments = createForm.assignments.filter((item) => item.division_id);
  if (validAssignments.length === 0) {
    createFormError.value = 'Bitte mindestens eine Abteilung auswählen.';
    return;
  }

  const seenDivisionIds = new Set<string>();
  for (const assignment of validAssignments) {
    if (seenDivisionIds.has(assignment.division_id)) {
      createFormError.value = 'Jede Abteilung darf nur einmal ausgewählt werden.';
      return;
    }
    seenDivisionIds.add(assignment.division_id);
  }

  const normalizedAssignments: MemberDivisionAssignment[] = validAssignments.map((item) => ({
    division_id: item.division_id,
    role: authStore.isBoard ? item.role : 'member',
  }));

  creatingMember.value = true;

  try {
    const externalId = createForm.external_id.trim();
    const created = await createMember(token, {
      display_name: displayName,
      email,
      external_id: externalId || null,
      status: 'ACTIVE',
      divisions: normalizedAssignments,
    });
    resetCreateForm();
    createOpen.value = false;
    actionSuccess.value = `Mitglied „${created.display_name}“ wurde direkt angelegt.`;
    await loadMembersAndPending();
  } catch (err) {
    createFormError.value =
      err instanceof Error ? err.message : 'Anlegen des Mitglieds fehlgeschlagen.';
  } finally {
    creatingMember.value = false;
  }
}

function openPersonalQrPoster(
  memberName: string,
  joinUrl: string,
  expiresAt: string,
  subtitle = 'Persönlicher Zugangs-QR für die App-Aktivierung',
): void {
  qrModal.title = `Einladung: ${memberName}`;
  qrModal.subtitle = subtitle;
  qrModal.joinUrl = joinUrl;
  qrModal.expiresAt = expiresAt;
  qrModal.kind = 'personal';
  qrModal.open = true;
}

async function handleApprovePending(member: MemberDetail): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    actionError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  approvingId.value = member.id;
  actionError.value = null;
  actionSuccess.value = null;

  try {
    const response = await approvePendingMember(token, member.id, { send_email: false });
    lastApprovedInvite.value = {
      memberName: response.member.display_name,
      joinUrl: response.join_url,
      expiresAt: response.invite_expires_at,
    };
    actionSuccess.value = `Beitrittsanfrage von „${response.member.display_name}“ wurde freigegeben.`;
    openPersonalQrPoster(
      response.member.display_name,
      response.join_url,
      response.invite_expires_at,
      'Freigegeben · Persönlicher Aktivierungs-QR',
    );
    await loadMembersAndPending();
  } catch (err) {
    actionError.value =
      err instanceof Error ? err.message : 'Freigabe der Beitrittsanfrage fehlgeschlagen.';
  } finally {
    approvingId.value = null;
  }
}

function startRejectPending(memberId: string): void {
  rejectingTargetId.value = memberId;
  rejectReason.value = '';
  actionError.value = null;
}

function cancelRejectPending(): void {
  rejectingTargetId.value = null;
  rejectReason.value = '';
}

async function confirmRejectPending(member: MemberDetail): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    actionError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  rejectingId.value = member.id;
  actionError.value = null;
  actionSuccess.value = null;

  try {
    const trimmedReason = rejectReason.value.trim();
    await rejectPendingMember(token, member.id, {
      reason: trimmedReason || null,
    });
    cancelRejectPending();
    actionSuccess.value = `Beitrittsanfrage von „${member.display_name}“ wurde abgelehnt.`;
    await loadMembersAndPending();
  } catch (err) {
    actionError.value =
      err instanceof Error ? err.message : 'Ablehnung der Beitrittsanfrage fehlgeschlagen.';
  } finally {
    rejectingId.value = null;
  }
}

async function handleMemberInviteQr(member: MemberDetail): Promise<void> {
  const token = authStore.accessToken;
  if (!token) {
    actionError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }

  invitingMemberId.value = member.id;
  actionError.value = null;

  try {
    const response = await createMemberInvite(token, member.id, { send_email: false });
    openPersonalQrPoster(
      member.display_name,
      response.join_url,
      response.expires_at,
    );
  } catch (err) {
    actionError.value =
      err instanceof Error ? err.message : 'Einladungs-QR konnte nicht erstellt werden.';
  } finally {
    invitingMemberId.value = null;
  }
}

async function handleDivisionJoinQr(): Promise<void> {
  const token = authStore.accessToken;
  const division = activeDivisionForQr.value;
  if (!token) {
    actionError.value = 'Keine aktive Sitzung gefunden.';
    return;
  }
  if (!division) {
    actionError.value = 'Keine Abteilung für den Beitritts-QR verfügbar.';
    return;
  }

  generatingDivisionQr.value = true;
  actionError.value = null;

  try {
    const result = await createDivisionJoinQr(token, division.id, {
      ttl_hours: 72,
    });
    qrModal.title = `Beitritt: ${division.name}`;
    qrModal.subtitle = `Hallenaushang · Code: ${result.join_code}`;
    qrModal.joinUrl = result.join_url;
    qrModal.expiresAt = result.expires_at;
    qrModal.kind = 'division';
    qrModal.open = true;
  } catch (err) {
    actionError.value =
      err instanceof Error ? err.message : 'Abteilungs-Beitritts-QR konnte nicht erstellt werden.';
  } finally {
    generatingDivisionQr.value = false;
  }
}

function openDeactivateModal(member: MemberDetail): void {
  deactivateModal.member = member;
  deactivateModal.status = 'SUSPENDED';
  deactivateModal.reason = '';
  deactivateModal.error = null;
  deactivateModal.open = true;
}

function closeDeactivateModal(): void {
  if (deactivateModal.submitting) {
    return;
  }
  deactivateModal.open = false;
  deactivateModal.member = null;
  deactivateModal.reason = '';
  deactivateModal.error = null;
}

async function confirmDeactivate(): Promise<void> {
  const token = authStore.accessToken;
  const target = deactivateModal.member;
  if (!token || !target) {
    deactivateModal.error = 'Keine aktive Sitzung gefunden.';
    return;
  }

  deactivateModal.submitting = true;
  deactivateModal.error = null;
  actionSuccess.value = null;
  actionError.value = null;

  try {
    const trimmedReason = deactivateModal.reason.trim();
    const response = await deactivateMember(token, target.id, {
      status: deactivateModal.status,
      reason: trimmedReason || null,
    });
    members.value = members.value.map((item) =>
      item.id === response.member.id ? response.member : item,
    );
    const statusText = deactivateModal.status === 'SUSPENDED' ? 'gesperrt' : 'als ausgetreten markiert';
    actionSuccess.value = `Mitglied „${response.member.display_name}“ wurde ${statusText} (${response.revoked_tokens_count} aktive Sitzungen widerrufen).`;
    deactivateModal.submitting = false;
    closeDeactivateModal();
    await loadMembersAndPending();
  } catch (err) {
    deactivateModal.error =
      err instanceof Error ? err.message : 'Deaktivierung fehlgeschlagen.';
    deactivateModal.submitting = false;
  }
}

function openReactivateModal(member: MemberDetail): void {
  reactivateModal.member = member;
  reactivateModal.reason = '';
  reactivateModal.error = null;
  reactivateModal.open = true;
}

function closeReactivateModal(): void {
  if (reactivateModal.submitting) {
    return;
  }
  reactivateModal.open = false;
  reactivateModal.member = null;
  reactivateModal.reason = '';
  reactivateModal.error = null;
}

async function confirmReactivate(): Promise<void> {
  const token = authStore.accessToken;
  const target = reactivateModal.member;
  if (!token || !target) {
    reactivateModal.error = 'Keine aktive Sitzung gefunden.';
    return;
  }

  reactivateModal.submitting = true;
  reactivateModal.error = null;
  actionSuccess.value = null;
  actionError.value = null;

  try {
    const trimmedReason = reactivateModal.reason.trim();
    const response = await reactivateMember(token, target.id, {
      reason: trimmedReason || null,
    });
    members.value = members.value.map((item) =>
      item.id === response.member.id ? response.member : item,
    );
    const baseText =
      target.status === 'SUSPENDED'
        ? `Sperre für „${response.member.display_name}“ wurde aufgehoben.`
        : `Mitglied „${response.member.display_name}“ wurde reaktiviert.`;
    let matrixNote = '';
    if (response.matrix_synced) {
      matrixNote = ' Matrix-Räume wurden wiederhergestellt.';
    } else if (response.matrix_sync_warning) {
      matrixNote = ` Hinweis zur Matrix-Synchronisierung: ${response.matrix_sync_warning}`;
    }
    actionSuccess.value = `${baseText}${matrixNote}`;
    reactivateModal.submitting = false;
    closeReactivateModal();
    await loadMembersAndPending();
  } catch (err) {
    reactivateModal.error =
      err instanceof Error ? err.message : 'Reaktivierung fehlgeschlagen.';
    reactivateModal.submitting = false;
  }
}

function openEditModal(member: MemberDetail): void {
  editModal.member = member;
  editModal.display_name = member.display_name;
  editModal.email = member.email;
  editModal.external_id = member.external_id ?? '';
  editModal.error = null;

  if (authStore.isBoard) {
    editModal.editableAssignments = member.divisions.map((div) => ({
      division_id: div.division_id,
      role: div.role,
    }));
    editModal.readonlyForeignDivisions = [];
  } else {
    editModal.editableAssignments = member.divisions
      .filter((div) => managedDivisionIds.value.has(div.division_id))
      .map((div) => ({
        division_id: div.division_id,
        role: div.role,
      }));
    editModal.readonlyForeignDivisions = member.divisions.filter(
      (div) => !managedDivisionIds.value.has(div.division_id),
    );
  }
  editModal.open = true;
}

function closeEditModal(): void {
  if (editModal.submitting) {
    return;
  }
  editModal.open = false;
  editModal.member = null;
  editModal.display_name = '';
  editModal.email = '';
  editModal.external_id = '';
  editModal.editableAssignments = [];
  editModal.readonlyForeignDivisions = [];
  editModal.error = null;
}

function addEditAssignmentRow(): void {
  const usedIds = new Set([
    ...editModal.editableAssignments.map((item) => item.division_id),
    ...editModal.readonlyForeignDivisions.map((item) => item.division_id),
  ]);
  const nextDivision = manageableDivisions.value.find((div) => !usedIds.has(div.id));
  editModal.editableAssignments.push({
    division_id: nextDivision?.id ?? '',
    role: 'member',
  });
}

function removeEditAssignmentRow(index: number): void {
  const totalCount =
    editModal.editableAssignments.length + editModal.readonlyForeignDivisions.length;
  if (!authStore.isBoard && totalCount <= 1) {
    return;
  }
  editModal.editableAssignments.splice(index, 1);
}

async function submitEditMember(): Promise<void> {
  const token = authStore.accessToken;
  const target = editModal.member;
  if (!token || !target) {
    editModal.error = 'Keine aktive Sitzung gefunden.';
    return;
  }

  const trimmedName = editModal.display_name.trim();
  const trimmedEmail = editModal.email.trim();
  if (!trimmedName || !trimmedEmail) {
    editModal.error = 'Name und E-Mail dürfen nicht leer sein.';
    return;
  }

  const cleanedEditable = editModal.editableAssignments.filter((item) => item.division_id);
  const foreignPreserved: MemberDivisionAssignment[] = editModal.readonlyForeignDivisions.map(
    (item) => ({
      division_id: item.division_id,
      role: item.role,
    }),
  );
  const combinedAssignments = [...cleanedEditable, ...foreignPreserved];

  if (!authStore.isBoard && combinedAssignments.length === 0) {
    editModal.error = 'Mindestens eine Abteilungszuordnung muss erhalten bleiben.';
    return;
  }

  const uniqueDivIds = new Set(combinedAssignments.map((item) => item.division_id));
  if (uniqueDivIds.size !== combinedAssignments.length) {
    editModal.error = 'Jede Abteilung darf pro Mitglied nur einmal zugeordnet werden.';
    return;
  }

  editModal.submitting = true;
  editModal.error = null;
  actionSuccess.value = null;
  actionError.value = null;

  try {
    const trimmedExternalId = editModal.external_id.trim();
    const updated = await updateMember(token, target.id, {
      display_name: trimmedName,
      email: trimmedEmail,
      external_id: trimmedExternalId || null,
      divisions: combinedAssignments,
    });
    members.value = members.value.map((item) => (item.id === updated.id ? updated : item));
    actionSuccess.value = `Profil und Rollen von „${updated.display_name}“ wurden aktualisiert.`;
    editModal.submitting = false;
    closeEditModal();
    await loadMembersAndPending();
  } catch (err) {
    editModal.error =
      err instanceof Error ? err.message : 'Speichern der Änderungen fehlgeschlagen.';
    editModal.submitting = false;
  }
}

async function handleCsvImported(): Promise<void> {
  actionSuccess.value = 'CSV-Import wurde erfolgreich durchgeführt.';
  await loadMembersAndPending();
}

onMounted(() => {
  void loadInitialData();
});
</script>

<template>
  <div class="space-y-6">
    <!-- Header & Primary Onboarding Actions -->
    <section class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs">
      <div class="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 class="text-2xl font-bold text-[var(--brand-secondary)]">
            Mitglieder & Onboarding
          </h1>
          <p class="mt-1 text-sm text-slate-600">
            Mitglieder direkt anlegen, offene Beitrittsanfragen freigeben, QR-Einladungen drucken und Bestände per CSV importieren.
          </p>
        </div>

        <div class="flex flex-wrap items-center gap-2">
          <button
            type="button"
            data-testid="open-create-member-btn"
            class="rounded-lg bg-[var(--brand-primary)] px-4 py-2 text-sm font-semibold text-white transition hover:opacity-90"
            @click="toggleCreatePanel"
          >
            {{ createOpen ? 'Formular schließen' : 'Neues Mitglied anlegen' }}
          </button>

          <button
            v-if="activeDivisionForQr"
            type="button"
            data-testid="division-join-qr-btn"
            :disabled="generatingDivisionQr"
            class="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-50 disabled:opacity-60"
            @click="handleDivisionJoinQr"
          >
            {{
              generatingDivisionQr
                ? 'Erstelle QR…'
                : `Abteilungs-Beitritts-QR (${activeDivisionForQr.name})`
            }}
          </button>

          <button
            v-if="authStore.isBoard"
            type="button"
            data-testid="open-csv-import-btn"
            class="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-50"
            @click="csvModalOpen = true"
          >
            CSV-Import
          </button>
        </div>
      </div>
    </section>

    <!-- Status / Error Banners -->
    <div
      v-if="loadError"
      role="alert"
      data-testid="members-load-error"
      class="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
    >
      {{ loadError }}
    </div>

    <div
      v-if="actionError"
      role="alert"
      data-testid="members-action-error"
      class="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
    >
      {{ actionError }}
    </div>

    <div
      v-if="actionSuccess"
      role="status"
      data-testid="members-action-success"
      class="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm font-medium text-emerald-800"
    >
      <span>{{ actionSuccess }}</span>
      <button
        v-if="lastApprovedInvite"
        type="button"
        data-testid="reopen-approved-qr-btn"
        class="rounded-lg border border-emerald-300 bg-white px-3 py-1 text-xs font-semibold text-emerald-800 hover:bg-emerald-100"
        @click="
          openPersonalQrPoster(
            lastApprovedInvite.memberName,
            lastApprovedInvite.joinUrl,
            lastApprovedInvite.expiresAt,
          )
        "
      >
        Einladungs-QR anzeigen
      </button>
    </div>

    <!-- Onboarding Path 1: Direct Member Creation Form -->
    <section
      v-if="createOpen"
      data-testid="create-member-panel"
      class="rounded-xl border border-slate-200 bg-white p-6 shadow-2xs"
    >
      <div class="flex items-center justify-between gap-2">
        <div class="flex items-center gap-2">
          <h2 class="text-lg font-semibold text-slate-900">
            Mitglied direkt anlegen
          </h2>
          <HelpTooltip
            label="Hilfe zur Direkt-Anlage"
            text="Direkt-Anlage: Sie legen das Mitglied direkt aktiv an und erhalten einen persönlichen Einladungs-QR-Code. Beim Abteilungs-Beitritts-QR scannt das Mitglied einen Aushang, bestätigt per E-Mail-Code und wartet auf Ihre Freigabe."
          />
        </div>
        <span class="text-xs text-slate-500">
          {{ authStore.isBoard ? 'Vorstands-Modus (alle Abteilungen & Rollen)' : 'Trainer-Modus (nur eigene Abteilungen, Rolle Mitglied)' }}
        </span>
      </div>

      <form
        data-testid="create-member-form"
        class="mt-4 space-y-4"
        @submit.prevent="handleCreateMember"
      >
        <div class="grid gap-4 sm:grid-cols-3">
          <div>
            <label for="member-display-name" class="block text-sm font-medium text-slate-700">
              Anzeigename *
            </label>
            <input
              id="member-display-name"
              v-model="createForm.display_name"
              data-testid="create-member-name"
              type="text"
              required
              maxlength="200"
              placeholder="z. B. Erika Musterfrau"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            />
          </div>

          <div>
            <label for="member-email" class="block text-sm font-medium text-slate-700">
              E-Mail *
            </label>
            <input
              id="member-email"
              v-model="createForm.email"
              data-testid="create-member-email"
              type="email"
              required
              maxlength="320"
              placeholder="erika@verein.de"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            />
          </div>

          <div>
            <div class="flex items-center gap-1.5">
              <label for="member-external-id" class="block text-sm font-medium text-slate-700">
                Mitgliedsnummer (optional)
              </label>
              <HelpTooltip
                label="Hilfe zur Mitgliedsnummer"
                text="Optionale Referenz auf eine externe ID aus Vereinsverwaltung oder Buchhaltung (z. B. Mitgliedsnummer). Es werden keine personenbezogenen Daten zurücksynchronisiert."
              />
            </div>
            <input
              id="member-external-id"
              v-model="createForm.external_id"
              data-testid="create-member-external-id"
              type="text"
              maxlength="128"
              placeholder="z. B. M-2026-042"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            />
          </div>
        </div>

        <div class="space-y-2">
          <div class="flex items-center justify-between">
            <span class="text-sm font-medium text-slate-700">Abteilungszuordnung *</span>
            <button
              v-if="manageableDivisions.length > createForm.assignments.length"
              type="button"
              data-testid="add-assignment-row-btn"
              class="text-xs font-semibold text-[var(--brand-primary)] hover:underline"
              @click="addAssignmentRow"
            >
              + Weitere Abteilung
            </button>
          </div>

          <div
            v-for="(assignment, idx) in createForm.assignments"
            :key="idx"
            class="flex flex-wrap items-center gap-3"
          >
            <select
              v-model="assignment.division_id"
              :data-testid="idx === 0 ? 'create-member-division-select' : `create-member-division-select-${idx}`"
              required
              class="min-w-48 flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
              @change="handleAssignmentDivisionChange(assignment)"
            >
              <option value="" disabled>Abteilung wählen…</option>
              <option
                v-for="division in manageableDivisions"
                :key="division.id"
                :value="division.id"
              >
                {{ division.name }}
              </option>
            </select>

            <select
              v-model="assignment.role"
              :data-testid="idx === 0 ? 'create-member-role-select' : `create-member-role-select-${idx}`"
              class="w-44 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            >
              <option
                v-for="roleOpt in roleOptionsForDivision(assignment.division_id)"
                :key="roleOpt.value"
                :value="roleOpt.value"
              >
                {{ roleOpt.label }}
              </option>
            </select>

            <button
              v-if="createForm.assignments.length > 1"
              type="button"
              class="rounded-lg border border-slate-300 px-2.5 py-2 text-xs text-slate-600 hover:bg-slate-50"
              @click="removeAssignmentRow(idx)"
            >
              Entfernen
            </button>
          </div>
        </div>

        <div
          v-if="createFormError"
          role="alert"
          data-testid="create-member-error"
          class="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800"
        >
          {{ createFormError }}
        </div>

        <div class="flex items-center justify-end gap-2">
          <button
            type="button"
            class="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            @click="createOpen = false"
          >
            Abbrechen
          </button>
          <button
            type="submit"
            data-testid="create-member-submit-btn"
            :disabled="creatingMember"
            class="rounded-lg bg-[var(--brand-primary)] px-4 py-2 text-sm font-semibold text-white transition hover:opacity-90 disabled:opacity-60"
          >
            {{ creatingMember ? 'Speichern…' : 'Mitglied anlegen' }}
          </button>
        </div>
      </form>
    </section>

    <!-- Onboarding Path 2: Pending Self-Join Approval Queue -->
    <section
      data-testid="pending-queue-section"
      class="rounded-xl border p-5 shadow-2xs"
      :class="
        pendingMembers.length > 0
          ? 'border-amber-300 bg-amber-50/70'
          : 'border-slate-200 bg-white'
      "
    >
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex items-center gap-2.5">
          <h2 class="text-base font-semibold text-slate-900">
            Offene Beitrittsanfragen
          </h2>
          <span
            data-testid="pending-count-badge"
            class="inline-flex rounded-full px-2.5 py-0.5 text-xs font-bold"
            :class="
              pendingMembers.length > 0
                ? 'bg-amber-200 text-amber-900'
                : 'bg-slate-100 text-slate-600'
            "
          >
            {{ pendingMembers.length }}
          </span>
        </div>
        <p class="text-xs text-slate-600">
          Selbstregistrierungen per Abteilungs-QR und E-Mail-Bestätigungscode.
        </p>
      </div>

      <p
        v-if="pendingMembers.length === 0"
        data-testid="pending-empty-state"
        class="mt-3 text-sm text-slate-500"
      >
        Derzeit liegen keine offenen Beitrittsanfragen vor.
      </p>

      <div v-else class="mt-4 space-y-3">
        <article
          v-for="pending in pendingMembers"
          :key="pending.id"
          data-testid="pending-member-card"
          :data-pending-member-id="pending.id"
          class="rounded-xl border border-amber-200 bg-white p-4 shadow-2xs"
        >
          <div class="flex flex-wrap items-center justify-between gap-3">
            <div>
              <div class="flex flex-wrap items-center gap-2">
                <span class="font-semibold text-slate-900">{{ pending.display_name }}</span>
                <span class="text-sm text-slate-600">{{ pending.email }}</span>
                <span class="rounded-full bg-amber-100 px-2.5 py-0.5 text-xs font-semibold text-amber-800">
                  Freigabe offen
                </span>
              </div>
              <div class="mt-1.5 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                <span>Eingegangen: {{ formatDateTime(pending.created_at) }}</span>
                <span
                  v-for="divItem in pending.divisions"
                  :key="divItem.division_id"
                  class="rounded-full bg-slate-100 px-2 py-0.5 font-medium text-slate-700"
                >
                  {{ divItem.name }}
                </span>
              </div>
            </div>

            <div class="flex flex-wrap items-center gap-2">
              <button
                type="button"
                :data-testid="`approve-member-btn-${pending.id}`"
                :disabled="approvingId === pending.id"
                class="rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-emerald-700 disabled:opacity-60"
                @click="handleApprovePending(pending)"
              >
                {{ approvingId === pending.id ? 'Freigabe…' : 'Freigeben' }}
              </button>

              <button
                v-if="rejectingTargetId !== pending.id"
                type="button"
                :data-testid="`reject-member-btn-${pending.id}`"
                class="rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-medium text-rose-700 transition hover:bg-rose-100"
                @click="startRejectPending(pending.id)"
              >
                Ablehnen
              </button>
            </div>
          </div>

          <!-- Inline Reject Confirmation -->
          <div
            v-if="rejectingTargetId === pending.id"
            class="mt-3 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3"
          >
            <input
              v-model="rejectReason"
              :data-testid="`reject-reason-input-${pending.id}`"
              type="text"
              maxlength="300"
              placeholder="Optionaler Ablehnungsgrund…"
              class="min-w-56 flex-1 rounded-lg border border-slate-300 px-3 py-1.5 text-xs text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            />
            <button
              type="button"
              :data-testid="`confirm-reject-btn-${pending.id}`"
              :disabled="rejectingId === pending.id"
              class="rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-60"
              @click="confirmRejectPending(pending)"
            >
              {{ rejectingId === pending.id ? 'Lehne ab…' : 'Ablehnung bestätigen' }}
            </button>
            <button
              type="button"
              class="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              @click="cancelRejectPending"
            >
              Abbrechen
            </button>
          </div>
        </article>
      </div>
    </section>

    <!-- Filter Bar -->
    <section class="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
      <form
        class="grid gap-3 sm:grid-cols-4"
        @submit.prevent="loadMembersAndPending"
      >
        <div>
          <label for="filter-division" class="block text-xs font-medium text-slate-600">
            Abteilung
          </label>
          <select
            id="filter-division"
            v-model="filterDivisionId"
            data-testid="filter-division-select"
            class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            @change="loadMembersAndPending"
          >
            <option value="">Alle Abteilungen</option>
            <option
              v-for="division in manageableDivisions"
              :key="division.id"
              :value="division.id"
            >
              {{ division.name }}
            </option>
          </select>
        </div>

        <div>
          <label for="filter-status" class="block text-xs font-medium text-slate-600">
            Status
          </label>
          <select
            id="filter-status"
            v-model="filterStatus"
            data-testid="filter-status-select"
            class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            @change="loadMembersAndPending"
          >
            <option value="">Alle Status</option>
            <option value="ACTIVE">Aktiv (ACTIVE)</option>
            <option value="PENDING_APPROVAL">Freigabe offen (PENDING_APPROVAL)</option>
            <option value="SUSPENDED">Gesperrt (SUSPENDED)</option>
            <option value="LEFT">Ausgetreten (LEFT)</option>
          </select>
        </div>

        <div>
          <label for="filter-search" class="block text-xs font-medium text-slate-600">
            Suche (Name / E-Mail)
          </label>
          <input
            id="filter-search"
            v-model="filterSearch"
            data-testid="filter-search-input"
            type="search"
            placeholder="Name oder E-Mail…"
            class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
          />
        </div>

        <div class="flex items-end gap-2">
          <button
            type="submit"
            data-testid="reload-members-btn"
            :disabled="loadingLists || loadingInitial"
            class="w-full rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 disabled:opacity-60"
          >
            {{ loadingLists || loadingInitial ? 'Lade…' : 'Aktualisieren' }}
          </button>
        </div>
      </form>
    </section>

    <!-- Members Table -->
    <section class="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-2xs">
      <div
        v-if="loadingInitial || loadingLists"
        data-testid="members-loading"
        class="p-8 text-center text-sm text-slate-500"
      >
        Mitglieder werden geladen…
      </div>

      <div
        v-else-if="members.length === 0"
        data-testid="members-empty"
        class="p-8 text-center text-sm text-slate-500"
      >
        Keine Mitglieder passend zu den aktuellen Filtern gefunden.
      </div>

      <div v-else class="overflow-x-auto">
        <table data-testid="members-table" class="min-w-full divide-y divide-slate-200 text-left text-sm">
          <thead class="bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-600">
            <tr>
              <th class="px-4 py-3">Mitglied</th>
              <th class="px-4 py-3">Status</th>
              <th class="px-4 py-3">Abteilungen & Rollen</th>
              <th class="px-4 py-3">Matrix-Konto</th>
              <th class="px-4 py-3 text-right">Aktionen</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-100">
            <tr
              v-for="member in members"
              :key="member.id"
              data-testid="member-row"
              :data-member-id="member.id"
              class="hover:bg-slate-50/60"
            >
              <td class="px-4 py-3.5 align-top">
                <div class="font-semibold text-slate-900">
                  {{ member.display_name }}
                </div>
                <div class="text-xs text-slate-600">
                  {{ member.email }}
                </div>
                <div v-if="member.external_id" class="mt-0.5 font-mono text-[11px] text-slate-500">
                  Nr.: {{ member.external_id }}
                </div>
              </td>

              <td class="px-4 py-3.5 align-top">
                <span
                  :data-testid="`member-status-badge-${member.id}`"
                  class="inline-flex rounded-full px-2.5 py-0.5 text-xs font-semibold"
                  :class="STATUS_BADGE_MAP[member.status].badgeClass"
                >
                  {{ STATUS_BADGE_MAP[member.status].label }}
                </span>
              </td>

              <td class="px-4 py-3.5 align-top">
                <div v-if="member.divisions.length === 0" class="text-xs text-slate-400">
                  Keine Abteilung
                </div>
                <div v-else class="flex flex-wrap gap-1.5">
                  <span
                    v-for="divItem in member.divisions"
                    :key="`${member.id}-${divItem.division_id}`"
                    class="inline-flex items-center rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700"
                  >
                    {{ divItem.name }} · {{ ROLE_LABELS[divItem.role] }}
                  </span>
                </div>
              </td>

              <td class="px-4 py-3.5 align-top text-xs">
                <span
                  v-if="member.matrix_user_id"
                  class="inline-flex rounded-md bg-emerald-50 px-2 py-0.5 font-mono text-emerald-800"
                >
                  {{ member.matrix_user_id }}
                </span>
                <span v-else class="text-slate-400">
                  Noch nicht verknüpft
                </span>
              </td>

              <td class="px-4 py-3.5 text-right align-top">
                <div class="flex flex-wrap justify-end gap-2">
                  <button
                    v-if="canEditMember(member)"
                    type="button"
                    :data-testid="`member-edit-btn-${member.id}`"
                    class="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50"
                    @click="openEditModal(member)"
                  >
                    Bearbeiten
                  </button>

                  <button
                    v-if="member.status === 'ACTIVE'"
                    type="button"
                    :data-testid="`member-invite-qr-btn-${member.id}`"
                    :disabled="invitingMemberId === member.id"
                    class="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:opacity-60"
                    @click="handleMemberInviteQr(member)"
                  >
                    {{ invitingMemberId === member.id ? 'Erstelle…' : 'Einladungs-QR' }}
                  </button>

                  <button
                    v-if="authStore.isBoard && member.status === 'ACTIVE'"
                    type="button"
                    :data-testid="`member-deactivate-btn-${member.id}`"
                    class="rounded-lg border border-rose-200 bg-rose-50 px-2.5 py-1.5 text-xs font-medium text-rose-700 transition hover:bg-rose-100"
                    @click="openDeactivateModal(member)"
                  >
                    Sperren / Austritt
                  </button>

                  <button
                    v-if="authStore.isBoard && (member.status === 'SUSPENDED' || member.status === 'LEFT')"
                    type="button"
                    :data-testid="`member-reactivate-btn-${member.id}`"
                    class="rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 py-1.5 text-xs font-medium text-emerald-700 transition hover:bg-emerald-100"
                    @click="openReactivateModal(member)"
                  >
                    {{ member.status === 'SUSPENDED' ? 'Sperre aufheben' : 'Reaktivieren' }}
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- Edit Member & Roles Modal -->
    <div
      v-if="editModal.open && editModal.member"
      role="dialog"
      aria-modal="true"
      aria-label="Mitglied und Rollen bearbeiten"
      data-testid="edit-member-modal"
      class="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-slate-900/60 p-4 sm:p-6"
      @click.self="closeEditModal"
    >
      <form
        class="my-auto w-full max-w-xl space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl"
        @submit.prevent="submitEditMember"
      >
        <div>
          <h2 class="text-lg font-bold text-slate-900">
            Mitglied &amp; Rollen bearbeiten
          </h2>
          <p class="mt-1 text-sm text-slate-600">
            Stammdaten, Abteilungen und Berechtigungsrollen für
            <span class="font-semibold">{{ editModal.member.display_name }}</span> anpassen.
          </p>
        </div>

        <div class="grid gap-4 sm:grid-cols-2">
          <div class="sm:col-span-2">
            <label for="edit-member-name" class="block text-sm font-medium text-slate-700">
              Anzeigename *
            </label>
            <input
              id="edit-member-name"
              v-model="editModal.display_name"
              data-testid="edit-member-name"
              type="text"
              required
              maxlength="200"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            />
          </div>

          <div>
            <label for="edit-member-email" class="block text-sm font-medium text-slate-700">
              E-Mail *
            </label>
            <input
              id="edit-member-email"
              v-model="editModal.email"
              data-testid="edit-member-email"
              type="email"
              required
              maxlength="320"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            />
          </div>

          <div>
            <label for="edit-member-external-id" class="block text-sm font-medium text-slate-700">
              Mitgliedsnummer (optional)
            </label>
            <input
              id="edit-member-external-id"
              v-model="editModal.external_id"
              data-testid="edit-member-external-id"
              type="text"
              maxlength="128"
              placeholder="z. B. M-2026-042"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            />
          </div>
        </div>

        <div class="space-y-2 border-t border-slate-100 pt-4">
          <div class="flex items-center justify-between">
            <span class="text-sm font-medium text-slate-700">Abteilungen &amp; Rollen</span>
            <button
              v-if="manageableDivisions.length > editModal.editableAssignments.length"
              type="button"
              data-testid="edit-add-assignment-row-btn"
              class="text-xs font-semibold text-[var(--brand-primary)] hover:underline"
              @click="addEditAssignmentRow"
            >
              + Weitere Abteilung
            </button>
          </div>

          <p
            v-if="editModal.editableAssignments.length === 0"
            class="text-xs text-slate-500"
          >
            Aktuell keine Abteilung zugeordnet.
          </p>

          <div
            v-for="(assignment, idx) in editModal.editableAssignments"
            :key="idx"
            class="flex flex-wrap items-center gap-3"
          >
            <select
              v-model="assignment.division_id"
              :data-testid="idx === 0 ? 'edit-member-division-select' : `edit-member-division-select-${idx}`"
              required
              class="min-w-44 flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
              @change="handleAssignmentDivisionChange(assignment)"
            >
              <option value="" disabled>Abteilung wählen…</option>
              <option
                v-for="division in manageableDivisions"
                :key="division.id"
                :value="division.id"
              >
                {{ division.name }}
              </option>
            </select>

            <select
              v-model="assignment.role"
              :data-testid="idx === 0 ? 'edit-member-role-select' : `edit-member-role-select-${idx}`"
              class="w-44 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            >
              <option
                v-for="roleOpt in roleOptionsForDivision(assignment.division_id)"
                :key="roleOpt.value"
                :value="roleOpt.value"
              >
                {{ roleOpt.label }}
              </option>
            </select>

            <button
              v-if="authStore.isBoard || editModal.editableAssignments.length + editModal.readonlyForeignDivisions.length > 1"
              type="button"
              :data-testid="`edit-remove-assignment-row-btn-${idx}`"
              class="rounded-lg border border-slate-300 px-2.5 py-2 text-xs text-slate-600 hover:bg-slate-50"
              @click="removeEditAssignmentRow(idx)"
            >
              Entfernen
            </button>
          </div>

          <div
            v-if="editModal.readonlyForeignDivisions.length > 0"
            data-testid="edit-readonly-foreign-divisions"
            class="mt-3 rounded-lg border border-slate-200 bg-slate-50 p-3"
          >
            <p class="text-xs font-medium text-slate-600">
              Weitere Abteilungen (schreibgeschützt, bleiben unverändert):
            </p>
            <div class="mt-1.5 flex flex-wrap gap-1.5">
              <span
                v-for="foreignDiv in editModal.readonlyForeignDivisions"
                :key="foreignDiv.division_id"
                class="inline-flex items-center rounded-full bg-slate-200/80 px-2.5 py-0.5 text-xs font-medium text-slate-700"
              >
                {{ foreignDiv.name }} · {{ ROLE_LABELS[foreignDiv.role] }}
              </span>
            </div>
          </div>
        </div>

        <div
          v-if="editModal.error"
          role="alert"
          data-testid="edit-member-error"
          class="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800"
        >
          {{ editModal.error }}
        </div>

        <div class="flex justify-end gap-2 pt-2">
          <button
            type="button"
            :disabled="editModal.submitting"
            class="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            @click="closeEditModal"
          >
            Abbrechen
          </button>
          <button
            type="submit"
            data-testid="edit-member-submit-btn"
            :disabled="editModal.submitting"
            class="rounded-lg bg-[var(--brand-primary)] px-4 py-2 text-sm font-semibold text-white transition hover:opacity-90 disabled:opacity-60"
          >
            {{ editModal.submitting ? 'Speichere…' : 'Änderungen speichern' }}
          </button>
        </div>
      </form>
    </div>

    <!-- Deactivate Member Modal (Board/Admin only) -->
    <div
      v-if="deactivateModal.open && deactivateModal.member"
      role="dialog"
      aria-modal="true"
      aria-label="Mitglied sperren oder Austritt erfassen"
      data-testid="deactivate-member-modal"
      class="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-slate-900/60 p-4"
      @click.self="closeDeactivateModal"
    >
      <div class="my-auto w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl">
        <h2 class="text-lg font-bold text-slate-900">
          Mitglied deaktivieren
        </h2>
        <p class="mt-1 text-sm text-slate-600">
          Für <span class="font-semibold">{{ deactivateModal.member.display_name }}</span> werden aktive Sitzungen widerrufen und Zugriffe beendet.
        </p>

        <div class="mt-4 space-y-4">
          <div>
            <label for="deactivate-status" class="block text-sm font-medium text-slate-700">
              Neuer Status
            </label>
            <select
              id="deactivate-status"
              v-model="deactivateModal.status"
              data-testid="deactivate-status-select"
              class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            >
              <option value="SUSPENDED">Gesperrt (SUSPENDED)</option>
              <option value="LEFT">Ausgetreten (LEFT)</option>
            </select>
          </div>

          <div>
            <label for="deactivate-reason" class="block text-sm font-medium text-slate-700">
              Grund (optional, wird protokolliert)
            </label>
            <input
              id="deactivate-reason"
              v-model="deactivateModal.reason"
              data-testid="deactivate-reason-input"
              type="text"
              maxlength="300"
              placeholder="z. B. Vereinsaustritt zum Monatsende"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            />
          </div>

          <div
            v-if="deactivateModal.error"
            role="alert"
            data-testid="deactivate-member-error"
            class="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800"
          >
            {{ deactivateModal.error }}
          </div>
        </div>

        <div class="mt-6 flex justify-end gap-2">
          <button
            type="button"
            :disabled="deactivateModal.submitting"
            class="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            @click="closeDeactivateModal"
          >
            Abbrechen
          </button>
          <button
            type="button"
            data-testid="confirm-deactivate-btn"
            :disabled="deactivateModal.submitting"
            class="rounded-lg bg-rose-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-rose-700 disabled:opacity-60"
            @click="confirmDeactivate"
          >
            {{ deactivateModal.submitting ? 'Speichere…' : 'Status setzen & widerrufen' }}
          </button>
        </div>
      </div>
    </div>

    <!-- Reactivate Member Modal (Board/Admin only) -->
    <div
      v-if="reactivateModal.open && reactivateModal.member"
      role="dialog"
      aria-modal="true"
      aria-label="Mitglied reaktivieren"
      data-testid="reactivate-member-modal"
      class="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-slate-900/60 p-4"
      @click.self="closeReactivateModal"
    >
      <div class="my-auto w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl">
        <h2 class="text-lg font-bold text-slate-900">
          {{ reactivateModal.member.status === 'SUSPENDED' ? 'Sperre aufheben' : 'Mitglied reaktivieren' }}
        </h2>
        <p class="mt-1 text-sm text-slate-600">
          <span class="font-semibold">{{ reactivateModal.member.display_name }}</span> wird wieder auf <span class="font-medium">Aktiv</span> gesetzt. Falls ein Matrix-Konto verknüpft ist, werden die Abteilungsräume automatisch wiederhergestellt.
        </p>

        <div class="mt-4 space-y-4">
          <div>
            <label for="reactivate-reason" class="block text-sm font-medium text-slate-700">
              Grund (optional, wird protokolliert)
            </label>
            <input
              id="reactivate-reason"
              v-model="reactivateModal.reason"
              data-testid="reactivate-reason-input"
              type="text"
              maxlength="500"
              placeholder="z. B. Beitrag beglichen / Wiedereintritt"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-[var(--brand-primary)] focus:outline-none"
            />
          </div>

          <div
            v-if="reactivateModal.error"
            role="alert"
            data-testid="reactivate-member-error"
            class="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800"
          >
            {{ reactivateModal.error }}
          </div>
        </div>

        <div class="mt-6 flex justify-end gap-2">
          <button
            type="button"
            :disabled="reactivateModal.submitting"
            class="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            @click="closeReactivateModal"
          >
            Abbrechen
          </button>
          <button
            type="button"
            data-testid="reactivate-confirm-btn"
            :disabled="reactivateModal.submitting"
            class="rounded-lg bg-emerald-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-emerald-700 disabled:opacity-60"
            @click="confirmReactivate"
          >
            {{
              reactivateModal.submitting
                ? 'Reaktiviere…'
                : reactivateModal.member.status === 'SUSPENDED'
                  ? 'Sperre aufheben'
                  : 'Reaktivieren'
            }}
          </button>
        </div>
      </div>
    </div>

    <!-- CSV Bulk Import Modal -->
    <CsvImportModal
      :open="csvModalOpen"
      @close="csvModalOpen = false"
      @imported="handleCsvImported"
    />

    <!-- Printable A4 QR Poster Modal -->
    <QrPosterModal
      :open="qrModal.open"
      :title="qrModal.title"
      :subtitle="qrModal.subtitle"
      :join-url="qrModal.joinUrl"
      :expires-at="qrModal.expiresAt"
      :kind="qrModal.kind"
      @close="qrModal.open = false"
    />
  </div>
</template>
