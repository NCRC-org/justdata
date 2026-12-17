/* The LendSight tours (script: "JustData tour scripts", Tour 2). Setup is offered when the page loads;
   reading a report is offered when the first report appears. Bump a version when its wording changes. */
JustDataTour.register({
  id: 'lendsight-setup',
  version: '2026-12-11',
  offerTitle: 'Take a one-minute tour?',
  offerText: 'We will point out where things are on this page.',
  steps: [
    { target: '.app-controls', side: 'right', align: 'start', title: 'Set up your analysis',
      text: 'Everything you choose is in this panel, and your report appears after you run it. Each report covers the five most recent years of HMDA mortgage data.' },
    { target: '.app-controls fieldset.app-step', side: 'right', align: 'start', title: 'Choose a place',
      text: 'Pick a state first. The county list opens after that. Each report covers one county.' },
    { target: '#lsStepOptions', side: 'right', align: 'start', title: 'Choose which loans to include',
      text: 'Home purchase loans are selected to start. Open "Filters applied to every analysis" to see what is fixed for every report.' },
    { target: '#runBtn', side: 'top', align: 'start', title: 'Run your report',
      text: 'A county someone has already pulled opens right away. A new county takes longer.' }
  ]
});

JustDataTour.register({
  id: 'lendsight-report',
  version: '2026-12-11',
  waitFor: '#results .app-table',
  offerTitle: 'Want a quick tour of this report?',
  offerText: 'We will point out the parts worth knowing.',
  steps: [
    { target: '#results .app-summary', side: 'bottom', align: 'start', title: 'Start with the big numbers',
      text: 'These are the headline figures for the most recent year.' },
    { target: '#resultsActions', side: 'bottom', align: 'end', title: 'Download, cite and check',
      text: 'Download the report, copy a citation, or jump to the Methods section. Read Methods before you cite a report.' },
    { target: '#results .app-table-wrap', side: 'top', align: 'start', title: 'Read the trend lines',
      text: 'The small line in each row shows the trend over time. Select a column heading to sort the table.' },
    { target: '#results .app-explain:not([hidden])', side: 'top', align: 'start', title: 'Where the words come from',
      text: 'Code writes most sentences from the data. A mark labeled "AI-generated text" shows where AI arranged or explained.' }
  ]
});
