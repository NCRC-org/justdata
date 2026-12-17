/* The DataExplorer setup tour (script: "JustData tour scripts", Tour 3, Part A). A step is skipped when
   its target is not showing, so a lender report and an area report each get the steps that apply. */
JustDataTour.register({
  id: 'dataexplorer-setup',
  version: '2026-12-11',
  offerTitle: 'Take a one-minute tour?',
  offerText: 'We will point out where things are on this page.',
  steps: [
    { target: '.de-p-type', side: 'right', align: 'start', title: 'Choose a report type',
      text: 'A lender report compares one lender with its peers. An area report looks at one metro area.' },
    { target: '#dePLenderField', side: 'right', align: 'start', title: 'Find the lender',
      text: 'Search by name or LEI, and check the headquarters shown, since lenders can share a name.' },
    { target: '#dePArea', side: 'right', align: 'start', title: 'Choose a metro',
      text: 'Pick the metro area to look at. Counties inside it can be turned on or off.' },
    { target: '#dePGeoStep', side: 'right', align: 'start', title: 'Choose where to look',
      text: 'Use the metros where the lender does most of its lending, where it has branches, one metro, or the whole country.' },
    { target: '#dePMore', side: 'right', align: 'start', title: 'Fine-tune the report',
      text: 'Choose who to compare with, which loan types to include and what to measure. The defaults match how regulators compare lenders.' },
    { target: '#runBtn', side: 'top', align: 'start', title: 'Run the report',
      text: 'The report opens on its own page when it is ready.' }
  ]
});
