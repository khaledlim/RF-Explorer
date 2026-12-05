"""Report labels; package metadata and advisory descriptions remain unchanged."""

from __future__ import annotations

from html import escape

from ..audit.exporters.i18n import DEFAULT_LANGUAGE, LANGUAGES

ENGLISH = {
    "Composant": "Component", "Composants": "Components",
    "Version": "Version", "Type": "Type", "Licences déclarées": "Declared licenses",
    "Description": "Description", "Dépendances": "Dependencies",
    "Version installée": "Installed version", "Avis": "Advisory",
    "CVE / alias": "CVE / aliases", "Sévérité": "Severity",
    "Versions corrigées": "Fixed versions", "Source": "Source",
    "Non renseignée": "Not provided", "Non renseignée par la source": "Not provided by source",
    "Inconnue": "Unknown",
    "Aucune version indiquée": "No version provided", "Aucune déclarée": "None declared",
    "Non évalué": "Not evaluated", "Audit non demandé": "Audit not requested",
    "Absent des résultats d'audit": "Missing from audit results",
    "Vulnérabilités détectées": "Vulnerabilities detected",
    "Aucun avis connu détecté": "No known advisory detected",
    "Synthèse": "Summary", "Propriété": "Property", "Valeur": "Value",
    "Projet": "Project", "Format": "Format", "Audit": "Audit", "Périmètre": "Scope",
    "Relations de dépendance": "Dependency relationships",
    "Composant source": "Source component", "Dépendance cible": "Target dependency",
    "Référence source": "Source reference", "Référence cible": "Target reference",
    "Vulnérabilités": "Vulnerabilities", "Couverture audit": "Audit coverage",
    "Statut": "Status", "Raison": "Reason", "Nombre d'avis": "Advisory count",
    "Détails": "Details", "(Lire la suite)": "(Read more)",
    "Inventaire des composants": "Component inventory",
    "Analyse des vulnérabilités": "Vulnerability analysis",
    "Impact des mises à jour": "Remediation impact",
    "Version cible": "Target version", "Avis associés": "Related advisories",
    "Blocages": "Blockers",
    "Conflits existants": "Existing conflicts",
    "Nouveau conflit déclaré": "New declared conflict",
    "Aucun nouveau conflit déclaré": "No new declared conflict",
    "Aucun correctif indiqué": "No fix listed",
    "Version introuvable sur PyPI": "Release not found on PyPI",
    "Aucun fichier non retiré sur PyPI": "No non-yanked files on PyPI",
    "Métadonnées PyPI indisponibles": "PyPI metadata unavailable",
    "Version cible invalide": "Invalid target version",
    "Métadonnées de l'environnement indisponibles ou incohérentes": "Environment metadata unavailable or inconsistent",
    "Version de Python incompatible": "Incompatible Python version",
    "Analyse des contraintes incomplète": "Incomplete constraint check",
    "Recherche": "Search", "Licence": "License", "Toutes les licences": "All licenses",
    "Réinitialiser": "Reset", "Rechercher un avis": "Search advisories",
    "Description et dépendances": "Description and dependencies",
    "composants": "components", "relations de dépendance": "dependency relationships",
    "Source : inventaire CycloneDX. Rapport autonome, sans ressources externes.":
        "Source: CycloneDX inventory. Standalone report, no external resources.",
    "Les filtres nécessitent JavaScript ; les tableaux restent consultables.":
        "Filters require JavaScript; tables remain available.",
    "Nom, version, licence, PURL…": "Name, version, license, PURL…",
    "Composant, CVE, avis…": "Component, CVE, advisory…",
}


# Additional translations in the same order as the audit report's non-English/French locales.
_EXTRA_LANGUAGES = ("fi", "it", "nl", "pt-br", "pt-pt")
_EXTRA = {
    "Software Bill of Materials (SBOM)": ("Ohjelmistokomponenttiluettelo (SBOM)", "Distinta base del software (SBOM)", "Softwarestuklijst (SBOM)", "Lista de materiais de software (SBOM)", "Lista de materiais de software (SBOM)"),
    "inventory-notice": (
        "Luettelo kattaa valitun ympäristön asennetut paketit ja niiden ilmoitetut lisenssit. Tarkistus etsii tunnettuja riippuvuuksien haavoittuvuuksia, ei sovelluskoodin vikoja. Tyhjä tulos ei takaa turvallisuutta. Vakavuus tulee OSV:stä (CVSS tai GitHub Advisory). Saman komponentin samat tiedotteet yhdistetään. Metatiedot ja tiedotekuvaukset säilyvät alkuperäisellä kielellä.",
        "L'inventario copre i pacchetti installati nell'ambito selezionato e le licenze dichiarate. L'audit cerca vulnerabilità note nelle dipendenze, non nel codice applicativo. L'assenza di avvisi non garantisce la sicurezza. La gravità proviene da OSV (CVSS o GitHub Advisory). Gli avvisi duplicati per componente sono raggruppati. Metadati e descrizioni restano nella lingua originale.",
        "De inventaris toont geïnstalleerde pakketten en opgegeven licenties binnen het gekozen bereik. De audit zoekt bekende kwetsbaarheden in afhankelijkheden, niet in applicatiecode. Geen adviezen betekent niet dat alles veilig is. Ernst komt uit OSV (CVSS of GitHub Advisory). Dubbele adviezen per component worden gegroepeerd. Metadata en beschrijvingen blijven in de oorspronkelijke taal.",
        "O inventário cobre os pacotes instalados no escopo selecionado e as licenças declaradas. A auditoria busca vulnerabilidades conhecidas nas dependências, não no código da aplicação. A ausência de avisos não garante segurança. A gravidade vem do OSV (CVSS ou GitHub Advisory). Avisos duplicados por componente são agrupados. Metadados e descrições permanecem no idioma original.",
        "O inventário abrange os pacotes instalados no âmbito selecionado e as licenças declaradas. A auditoria procura vulnerabilidades conhecidas nas dependências, não no código da aplicação. A ausência de avisos não garante segurança. A gravidade vem do OSV (CVSS ou GitHub Advisory). Os avisos duplicados por componente são agrupados. Os metadados e as descrições mantêm o idioma original.",
    ),
    "impact-notice": (
        "Kohteet tarkistetaan erikseen asentamatta paketteja käyttäen ympäristön Python-vaatimuksia ja PyPI-metatietoja. Lisäriippuvuuksia, Condan ratkaisua, jakelutiedostojen yhteensopivuutta ja ajonaikaista toimintaa ei tarkisteta.",
        "Ogni versione viene verificata separatamente senza installare pacchetti, usando i requisiti Python dell'ambiente e i metadati PyPI. Extra, risoluzione Conda, compatibilità dei file e comportamento in esecuzione non sono verificati.",
        "Elke doelversie wordt afzonderlijk en zonder installatie getoetst aan de Python-vereisten van de omgeving en PyPI-metagegevens. Extra's, Conda-resolutie, bestandscompatibiliteit en gedrag tijdens uitvoering worden niet gecontroleerd.",
        "Cada versão é verificada separadamente, sem instalação, usando os requisitos Python do ambiente e os metadados do PyPI. Extras, resolução Conda, compatibilidade dos arquivos e comportamento em execução não são verificados.",
        "Cada versão é verificada separadamente, sem instalação, com os requisitos Python do ambiente e os metadados do PyPI. Extras, resolução Conda, compatibilidade dos ficheiros e comportamento em execução não são verificados.",
    ),
    "audit-summary": (
        "Arvioitu {evaluated}/{total} komponenttia: {affected} tunnettuja tiedotteita, {clear} ilman tunnettuja tiedotteita ja {skipped} arvioimatta. {findings} erillistä komponentin ja tiedotteen yhdistelmää.",
        "{evaluated}/{total} componenti valutati: {affected} con avvisi noti, {clear} senza avvisi noti e {skipped} non valutati. {findings} associazioni distinte tra componente e avviso.",
        "{evaluated}/{total} componenten beoordeeld: {affected} met bekende adviezen, {clear} zonder bekende adviezen en {skipped} niet beoordeeld. {findings} unieke combinaties van component en advies.",
        "{evaluated}/{total} componentes avaliados: {affected} com avisos conhecidos, {clear} sem avisos conhecidos e {skipped} não avaliados. {findings} pares distintos de componente e aviso.",
        "{evaluated}/{total} componentes avaliados: {affected} com avisos conhecidos, {clear} sem avisos conhecidos e {skipped} não avaliados. {findings} pares distintos de componente e aviso.",
    ),
    "Vulnerability analysis not performed. Use --audit.": (
        "Haavoittuvuusanalyysiä ei tehty. Käytä valitsinta --audit.",
        "Analisi delle vulnerabilità non eseguita. Usare --audit.",
        "Kwetsbaarheidsanalyse niet uitgevoerd. Gebruik --audit.",
        "Análise de vulnerabilidades não realizada. Use --audit.",
        "Análise de vulnerabilidades não realizada. Utilize --audit.",
    ),
    "audit-source": ("Lähde: {service}, pip-audit {version}. UTC: {date}.", "Fonte: {service} tramite pip-audit {version}. Data UTC: {date}.", "Bron: {service} via pip-audit {version}. UTC-datum: {date}.", "Fonte: {service} via pip-audit {version}. Data UTC: {date}.", "Fonte: {service} via pip-audit {version}. Data UTC: {date}."),
    "latest-unavailable": ("PyPI:n uusinta versiota ei saatu: {names}.", "Ultima versione PyPI non recuperata per: {names}.", "Nieuwste PyPI-versie niet opgehaald voor: {names}.", "Versão mais recente do PyPI não obtida para: {names}.", "Versão mais recente do PyPI não obtida para: {names}."),
    "Component": ("Komponentti", "Componente", "Component", "Componente", "Componente"),
    "Version": ("Versio", "Versione", "Versie", "Versão", "Versão"),
    "Type": ("Tyyppi", "Tipo", "Type", "Tipo", "Tipo"),
    "Declared licenses": ("Ilmoitetut lisenssit", "Licenze dichiarate", "Opgegeven licenties", "Licenças declaradas", "Licenças declaradas"),
    "Installed version": ("Asennettu versio", "Versione installata", "Geïnstalleerde versie", "Versão instalada", "Versão instalada"),
    "Advisory": ("Tietoturvatiedote", "Avviso", "Beveiligingsadvies", "Aviso", "Aviso"),
    "CVE / aliases": ("CVE / aliakset", "CVE / alias", "CVE / aliassen", "CVE / aliases", "CVE / aliases"),
    "Severity": ("Vakavuus", "Gravità", "Ernst", "Gravidade", "Gravidade"),
    "Fixed versions": ("Korjatut versiot", "Versioni corrette", "Versies met correctie", "Versões corrigidas", "Versões corrigidas"),
    "Description": ("Kuvaus", "Descrizione", "Beschrijving", "Descrição", "Descrição"),
    "Source": ("Lähde", "Fonte", "Bron", "Fonte", "Fonte"),
    "Unknown": ("Tuntematon", "Sconosciuta", "Onbekend", "Desconhecida", "Desconhecida"),
    "Not provided": ("Ei ilmoitettu", "Non indicato", "Niet opgegeven", "Não informado", "Não indicado"),
    "No version provided": ("Versiota ei ilmoitettu", "Nessuna versione indicata", "Geen versie opgegeven", "Nenhuma versão informada", "Nenhuma versão indicada"),
    "No fix listed": ("Korjausta ei ilmoitettu", "Nessuna correzione indicata", "Geen correctie vermeld", "Nenhuma correção informada", "Nenhuma correção indicada"),
    "Details": ("Tiedot", "Dettagli", "Details", "Detalhes", "Detalhes"),
    "Dependencies": ("Riippuvuudet", "Dipendenze", "Afhankelijkheden", "Dependências", "Dependências"),
    "None declared": ("Ei ilmoitettu", "Nessuna dichiarata", "Geen opgegeven", "Nenhuma declarada", "Nenhuma declarada"),
    "(Read more)": ("(Lue lisää)", "(Leggi di più)", "(Meer lezen)", "(Leia mais)", "(Ler mais)"),
    "latest": ("uusin", "più recente", "nieuwste", "mais recente", "mais recente"),
    "Component inventory": ("Komponenttiluettelo", "Inventario dei componenti", "Componenteninventaris", "Inventário de componentes", "Inventário de componentes"),
    "Vulnerability analysis": ("Haavoittuvuusanalyysi", "Analisi delle vulnerabilità", "Kwetsbaarheidsanalyse", "Análise de vulnerabilidades", "Análise de vulnerabilidades"),
    "Remediation impact": ("Korjausten vaikutus", "Impatto delle correzioni", "Impact van herstelmaatregelen", "Impacto das correções", "Impacto das correções"),
    "Target version": ("Kohdeversio", "Versione di destinazione", "Doelversie", "Versão de destino", "Versão de destino"),
    "Related advisories": ("Aiheeseen liittyvät tiedotteet", "Avvisi correlati", "Gerelateerde adviezen", "Avisos relacionados", "Avisos relacionados"),
    "Status": ("Tila", "Stato", "Status", "Status", "Estado"),
    "Blockers": ("Esteet", "Impedimenti", "Blokkades", "Bloqueios", "Bloqueios"),
    "Existing conflicts": ("Aiemmat ristiriidat", "Conflitti esistenti", "Bestaande conflicten", "Conflitos existentes", "Conflitos existentes"),
    "New declared conflict": ("Uusi ilmoitettu ristiriita", "Nuovo conflitto dichiarato", "Nieuw gedeclareerd conflict", "Novo conflito declarado", "Novo conflito declarado"),
    "No new declared conflict": ("Ei uutta ilmoitettua ristiriitaa", "Nessun nuovo conflitto dichiarato", "Geen nieuw gedeclareerd conflict", "Nenhum novo conflito declarado", "Nenhum novo conflito declarado"),
    "Release not found on PyPI": ("Julkaisua ei löytynyt PyPI:stä", "Versione non trovata su PyPI", "Release niet gevonden op PyPI", "Versão não encontrada no PyPI", "Versão não encontrada no PyPI"),
    "No non-yanked files on PyPI": ("PyPI:ssä ei ole vetämättömiä tiedostoja", "Nessun file non ritirato su PyPI", "Geen niet-ingetrokken bestanden op PyPI", "Nenhum arquivo não retirado no PyPI", "Nenhum ficheiro não retirado no PyPI"),
    "PyPI metadata unavailable": ("PyPI-metatietoja ei saatavilla", "Metadati PyPI non disponibili", "PyPI-metagegevens niet beschikbaar", "Metadados do PyPI indisponíveis", "Metadados do PyPI indisponíveis"),
    "Invalid target version": ("Virheellinen kohdeversio", "Versione di destinazione non valida", "Ongeldige doelversie", "Versão de destino inválida", "Versão de destino inválida"),
    "Environment metadata unavailable or inconsistent": ("Ympäristön metatiedot puuttuvat tai ovat ristiriitaisia", "Metadati dell'ambiente non disponibili o incoerenti", "Omgevingsgegevens ontbreken of zijn inconsistent", "Metadados do ambiente indisponíveis ou inconsistentes", "Metadados do ambiente indisponíveis ou inconsistentes"),
    "Incompatible Python version": ("Yhteensopimaton Python-versio", "Versione di Python incompatibile", "Incompatibele Python-versie", "Versão do Python incompatível", "Versão do Python incompatível"),
    "Incomplete constraint check": ("Rajoitusten tarkistus on puutteellinen", "Verifica dei vincoli incompleta", "Onvolledige controle van vereisten", "Verificação incompleta de restrições", "Verificação incompleta de restrições"),
    "Impact analysis not performed. Generate the report with --audit.": ("Vaikutusanalyysiä ei tehty. Luo raportti valitsimella --audit.", "Analisi d'impatto non eseguita. Generare il report con --audit.", "Impactanalyse niet uitgevoerd. Genereer het rapport met --audit.", "Análise de impacto não realizada. Gere o relatório com --audit.", "Análise de impacto não realizada. Gere o relatório com --audit."),
    "No advisories to analyze.": ("Ei analysoitavia tiedotteita.", "Nessun avviso da analizzare.", "Geen adviezen om te analyseren.", "Nenhum aviso para analisar.", "Nenhum aviso para analisar."),
    "No remediation issues detected.": ("Korjausongelmia ei havaittu.", "Nessun problema rilevato per le correzioni.", "Geen problemen met de herstelmaatregelen gevonden.", "Nenhum problema com as correções foi detectado.", "Não foram detetados problemas com as correções."),
    "Search": ("Haku", "Cerca", "Zoeken", "Buscar", "Pesquisar"),
    "License": ("Lisenssi", "Licenza", "Licentie", "Licença", "Licença"),
    "All licenses": ("Kaikki lisenssit", "Tutte le licenze", "Alle licenties", "Todas as licenças", "Todas as licenças"),
    "All components": ("Kaikki komponentit", "Tutti i componenti", "Alle componenten", "Todos os componentes", "Todos os componentes"),
    "Language": ("Kieli", "Lingua", "Taal", "Idioma", "Idioma"),
    "Reset": ("Nollaa", "Reimposta", "Wissen", "Redefinir", "Repor"),
    "Search advisories": ("Hae tiedotteita", "Cerca avvisi", "Zoek adviezen", "Buscar avisos", "Pesquisar avisos"),
    "Description and dependencies": ("Kuvaus ja riippuvuudet", "Descrizione e dipendenze", "Beschrijving en afhankelijkheden", "Descrição e dependências", "Descrição e dependências"),
    "components": ("komponenttia", "componenti", "componenten", "componentes", "componentes"),
    "dependency relationships": ("riippuvuussuhdetta", "relazioni di dipendenza", "afhankelijkheidsrelaties", "relações de dependência", "relações de dependência"),
    "components displayed": ("komponenttia näkyvissä", "componenti visualizzati", "componenten weergegeven", "componentes exibidos", "componentes apresentados"),
    "advisories displayed": ("tiedotetta näkyvissä", "avvisi visualizzati", "adviezen weergegeven", "avisos exibidos", "avisos apresentados"),
    "Source: CycloneDX inventory. Standalone report, no external resources.": ("Lähde: CycloneDX-luettelo. Itsenäinen raportti, ei ulkoisia resursseja.", "Fonte: inventario CycloneDX. Report autonomo senza risorse esterne.", "Bron: CycloneDX-inventaris. Zelfstandig rapport zonder externe bronnen.", "Fonte: inventário CycloneDX. Relatório independente, sem recursos externos.", "Fonte: inventário CycloneDX. Relatório autónomo, sem recursos externos."),
    "Filters require JavaScript; tables remain available.": ("Suodattimet tarvitsevat JavaScriptiä; taulukot ovat silti käytettävissä.", "I filtri richiedono JavaScript; le tabelle restano consultabili.", "Filters vereisen JavaScript; tabellen blijven beschikbaar.", "Os filtros exigem JavaScript; as tabelas continuam disponíveis.", "Os filtros requerem JavaScript; as tabelas continuam disponíveis."),
    "Name, version, license, PURL…": ("Nimi, versio, lisenssi, PURL…", "Nome, versione, licenza, PURL…", "Naam, versie, licentie, PURL…", "Nome, versão, licença, PURL…", "Nome, versão, licença, PURL…"),
    "Component, CVE, advisory…": ("Komponentti, CVE, tiedote…", "Componente, CVE, avviso…", "Component, CVE, advies…", "Componente, CVE, aviso…", "Componente, CVE, aviso…"),
}


def translations(french: str, english: str | None = None, *, key: str | None = None) -> dict[str, str]:
    english = ENGLISH.get(french, french) if english is None else english
    localized = dict(zip(_EXTRA_LANGUAGES, _EXTRA.get(key or english, ())))
    return {"en": english, "fr": french, **localized}


def attributes(french: str, english: str | None = None, *, prefix: str = "", key: str | None = None,
               extra: dict[str, str] | None = None) -> str:
    return " ".join(
        f'data-{prefix}{lang}="{escape(text, quote=True)}"'
        for lang, text in {**translations(french, english, key=key), **(extra or {})}.items()
    )


def bilingual(french: str, english: str | None = None, *, key: str | None = None,
              extra: dict[str, str] | None = None) -> str:
    english = ENGLISH.get(french, french) if english is None else english
    return f'<span {attributes(french, english, key=key, extra=extra)}>{escape(english)}</span>'


def extra_audit_summaries(counts: dict[str, int], audit: dict | None) -> dict[str, str]:
    summaries = {}
    for index, lang in enumerate(_EXTRA_LANGUAGES):
        body = _EXTRA["audit-summary"][index].format_map(counts)
        if audit is None:
            body = _EXTRA["Vulnerability analysis not performed. Use --audit."][index] + " " + body
        else:
            metadata = audit.get("metadata", {})
            body += " " + _EXTRA["audit-source"][index].format(
                service=metadata.get("service", "PyPI"), version=metadata.get("tool_version", ""),
                date=metadata.get("completed_at", _EXTRA["Not provided"][index]),
            )
            if metadata.get("latest_unavailable"):
                body += " " + _EXTRA["latest-unavailable"][index].format(names=", ".join(metadata["latest_unavailable"]))
        summaries[lang] = body
    return summaries
