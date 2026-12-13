/* The DataExplorer report tour (script: "JustData tour scripts", Tour 3, Part B). Offered once the
   report's summary has drawn. Steps whose targets this page lacks (an area report has no peer tabs) are skipped. */
JustDataTour.register({
  id: 'dataexplorer-report',
  version: '2026-12-11',
  waitFor: '#deSummary > *',
  offerTitle: 'Want a quick tour of this report?',
  offerText: 'We will point out the parts worth knowing.',
  steps: [
    { target: '#deInfo', side: 'bottom', align: 'start', title: 'What you asked for',
      text: 'The filters you chose and the markets analyzed are recorded here, so you always know what the numbers cover.' },
    { target: '#deSection2', side: 'top', align: 'start', title: 'Compare with peers',
      text: 'Switch tabs to change the loans shown. An asterisk marks a share that differs from peers by more than chance would explain.' },
    { target: '#deExportXlsx', side: 'bottom', align: 'end', title: 'Take the data with you',
      text: 'The Excel file holds more years and every market, with methods and definitions.' },
    { target: '#deMethods', side: 'top', align: 'start', title: 'Check how it was built',
      text: 'Sources, definitions and calculations are here. Read this before you cite a report.' }
  ]
});
