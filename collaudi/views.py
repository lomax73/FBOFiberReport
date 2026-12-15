from dataclasses import dataclass
from pathlib import Path

from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib import messages
from django.http import HttpResponse
from django.views.decorators.http import require_POST
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.text import slugify
from django.views.generic import CreateView, DeleteView, DetailView, ListView, TemplateView, UpdateView
from weasyprint import HTML

from . import portal_client, report_i18n, services
from .forms import FiberStrandAttachmentForm, FiberMeasurementFormSet, FiberStrandForm, FiberTestForm, ProjectForm
from .models import FiberStrandAttachment, FiberStrand, FiberTest, Project


@dataclass
class ClienteInfo:
    """Dati del cliente risolti dall'anagrafica condivisa nel Portale."""

    id: str = ''
    ragione_sociale: str = ''
    indirizzo: str = ''
    cap: str = ''
    citta: str = ''
    provincia: str = ''
    piva: str = ''
    email: str = ''
    telefono: str = ''
    note: str = ''

    def __str__(self):
        return self.ragione_sociale

    def full_address(self):
        """Indirizzo completo su un'unica riga: via, CAP città (provincia)."""
        citta_part = ' '.join(part for part in [self.cap, self.citta] if part)
        if citta_part and self.provincia:
            citta_part = f'{citta_part} ({self.provincia})'
        return ', '.join(part for part in [self.indirizzo, citta_part] if part)


def _attach_clienti(projects):
    """Risolve client_id -> dati cliente per una lista di progetti con UNA
    sola chiamata al Portale (non una per riga). Nessun errore se il
    Portale non risponde o il progetto non ha un cliente collegato:
    project.cliente resta None."""
    projects = list(projects)
    try:
        by_id = {c['id']: c for c in portal_client.list_clienti()}
    except portal_client.PortalUnavailableError:
        by_id = {}
    for project in projects:
        if not project.client_id:
            project.cliente = None
            continue
        dati = by_id.get(str(project.client_id))
        project.cliente = ClienteInfo(**dati) if dati else ClienteInfo(ragione_sociale='Cliente non disponibile')
    return projects


class CalculatorView(LoginRequiredMixin, TemplateView):
    template_name = 'collaudi/calculator.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['coefficients'] = services.coefficients_for_calculator()
        return context


class ProjectListView(LoginRequiredMixin, ListView):
    model = Project
    template_name = 'collaudi/project_list.html'
    context_object_name = 'projects'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['projects'] = _attach_clienti(context['projects'])
        return context


class ProjectCreateView(LoginRequiredMixin, CreateView):
    model = Project
    form_class = ProjectForm
    template_name = 'collaudi/project_form.html'


class ProjectUpdateView(LoginRequiredMixin, UpdateView):
    model = Project
    form_class = ProjectForm
    template_name = 'collaudi/project_form.html'


class ProjectDeleteView(LoginRequiredMixin, DeleteView):
    model = Project
    template_name = 'collaudi/project_confirm_delete.html'
    success_url = reverse_lazy('project-list')


class ProjectDetailView(LoginRequiredMixin, DetailView):
    model = Project
    template_name = 'collaudi/project_detail.html'
    context_object_name = 'project'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['fiber_tests'] = self.object.fiber_tests.prefetch_related('strands__measurements')
        context['topology_svg'] = services.build_topology_svg(self.object, context['fiber_tests'])
        _attach_clienti([self.object])
        return context


class FiberTestCreateView(LoginRequiredMixin, CreateView):
    model = FiberTest
    form_class = FiberTestForm
    template_name = 'collaudi/fibertest_form.html'

    def get_project(self):
        return get_object_or_404(Project, pk=self.kwargs['project_pk'])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['project'] = self.get_project()
        context['fiber_type_wavelengths'] = services.fiber_type_wavelength_map()
        return context

    def form_valid(self, form):
        form.instance.project = self.get_project()
        response = super().form_valid(form)
        self.object.sync_strands_and_measurements()
        return response

    def get_success_url(self):
        return reverse('fibertest-measurements', args=[self.object.pk])


class FiberTestUpdateView(LoginRequiredMixin, UpdateView):
    model = FiberTest
    form_class = FiberTestForm
    template_name = 'collaudi/fibertest_form.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['project'] = self.object.project
        context['fiber_type_wavelengths'] = services.fiber_type_wavelength_map()
        return context

    def form_valid(self, form):
        response = super().form_valid(form)
        self.object.sync_strands_and_measurements()
        return response

    def get_success_url(self):
        return reverse('project-detail', args=[self.object.project_id])


class FiberTestDeleteView(LoginRequiredMixin, DeleteView):
    model = FiberTest
    template_name = 'collaudi/fibertest_confirm_delete.html'

    def get_success_url(self):
        return reverse('project-detail', args=[self.object.project_id])


@login_required
def strand_update(request, pk):
    strand = get_object_or_404(FiberStrand, pk=pk)
    fiber_test = strand.fiber_test
    if request.method == 'POST':
        form = FiberStrandForm(request.POST, request.FILES, instance=strand)
        if form.is_valid():
            form.save()
            strand.sync_measurements(fiber_test.selected_wavelengths)
            return redirect('fibertest-measurements', pk=fiber_test.pk)
    else:
        form = FiberStrandForm(instance=strand)
    return render(request, 'collaudi/strand_form.html', {
        'project': fiber_test.project,
        'fiber_test': fiber_test,
        'strand': strand,
        'form': form,
    })


@login_required
def fibertest_measurements(request, pk):
    fiber_test = get_object_or_404(FiberTest, pk=pk)
    strands = list(fiber_test.strands.prefetch_related('measurements').all())

    if request.method == 'POST':
        formsets = [
            FiberMeasurementFormSet(request.POST, instance=strand, prefix=f'fibra{strand.pk}')
            for strand in strands
        ]
        if all(fs.is_valid() for fs in formsets):
            for fs in formsets:
                fs.save()
            return redirect('project-detail', pk=fiber_test.project_id)
    else:
        formsets = [
            FiberMeasurementFormSet(instance=strand, prefix=f'fibra{strand.pk}')
            for strand in strands
        ]

    strand_groups = [
        {'strand': strand, 'formset': fs, 'rows': list(zip(fs.forms, strand.measurements.all()))}
        for strand, fs in zip(strands, formsets)
    ]
    for strand in strands:  # PDF caricati prima delle anteprime: genera al volo
        for attachment in strand.attachments.all():
            attachment.make_preview()
    return render(request, 'collaudi/fibertest_measurements.html', {
        'project': fiber_test.project,
        'fiber_test': fiber_test,
        'strand_groups': strand_groups,
        'attachment_form': FiberStrandAttachmentForm(),
    })


@login_required
@require_POST
def attachment_add(request, pk):
    strand = get_object_or_404(FiberStrand, pk=pk)
    test_pk = strand.fiber_test_id
    files = request.FILES.getlist('file')
    description = request.POST.get('description', '')[:200]
    if not files:
        messages.error(request, 'Seleziona almeno un file (foto o PDF) da caricare.')
        return redirect('fibertest-measurements', pk=test_pk)
    saved = 0
    for f in files:
        form = FiberStrandAttachmentForm({'description': description}, {'file': f})
        if form.is_valid():
            form.instance.strand = strand
            attachment = form.save()
            attachment.make_preview()
            saved += 1
        else:
            messages.error(request, f'{f.name}: ' + ' '.join(form.errors.get('file', ['file non valido.'])))
    if saved:
        messages.success(request, f'{saved} file caricati.')
    return redirect('fibertest-measurements', pk=test_pk)


@login_required
@require_POST
def attachment_delete(request, pk):
    attachment = get_object_or_404(FiberStrandAttachment, pk=pk)
    test_pk = attachment.strand.fiber_test_id
    attachment.file.delete(save=False)
    attachment.preview.delete(save=False)
    attachment.delete()
    return redirect('fibertest-measurements', pk=test_pk)


@login_required
def project_report_pdf(request, pk):
    project = get_object_or_404(Project, pk=pk)
    _attach_clienti([project])
    fiber_tests = list(project.fiber_tests.prefetch_related('strands__measurements', 'strands__attachments'))
    logo_uri = Path(project.logo.path).as_uri() if project.logo else None
    lang = project.report_language
    t = report_i18n.strings(lang)
    now = timezone.localtime()

    for test in fiber_tests:
        test.fiber_type_label_text = test.fiber_type_label(lang)
        test.splice_type_label_text = test.splice_type_label(lang)
        test.connector_type_label_text = test.connector_type_label(lang)
        for strand in test.strands.all():
            strand.direction_mode_label_text = strand.direction_mode_label(lang)
            for measurement in strand.measurements.all():
                measurement.direction_label_text = measurement.direction_label(lang)

    html_string = render_to_string('collaudi/report_pdf.html', {
        'project': project,
        'fiber_tests': fiber_tests,
        'topology_svg': services.build_topology_svg(project, fiber_tests),
        'logo_uri': logo_uri,
        'now': now,
        'request': request,
        'lang': lang,
        't': t,
        'generated_text': t['generated_on'].format(date=now.strftime('%d/%m/%Y'), time=now.strftime('%H:%M')),
        'tolerance_text': t['tolerance'].format(value=project.tolerance_percent),
    })
    pdf_bytes = HTML(string=html_string, base_url=request.build_absolute_uri('/')).write_pdf()

    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    filename = f'report-{slugify(project.name)}_{lang.upper()}.pdf'
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response
