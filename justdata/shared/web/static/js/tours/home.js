/* The home page tour (script: "JustData tour scripts", Tour 1). Plain words, five steps.
   Bump version when the wording changes: people who did not tick Don't show this again see it once more. */
JustDataTour.register({
  id: 'home',
  version: '2026-12-11',
  offerTitle: 'Take a one-minute tour?',
  offerText: 'We will point out where things are on this page.',
  steps: [
    { target: '[data-tour="home-reports"]', side: 'top', align: 'start', title: 'Pick a report',
      text: 'Each card answers one question. LendSight covers mortgage lending, BizSight covers small business lending and BranchSight covers bank branches.' },
    { target: '[data-tour="home-explorer"]', side: 'top', align: 'end', title: 'Go deeper with DataExplorer',
      text: 'Compare one lender with its peers across the metros it serves, or look at a single metro area.' },
    { target: '#menuToggle', side: 'bottom', align: 'start', title: 'Move between reports',
      text: 'Open the menu to jump to any report from any page.' },
    { target: '#userMenuToggle', side: 'bottom', align: 'end', title: 'Your account',
      text: 'Select your email to open your account. See every report you have pulled, update your details, or delete your account.' },
    { target: '#eaBadge', side: 'bottom', align: 'start', title: 'Questions or feedback',
      text: 'Select the badge to reopen the early access note, read the questions and answers, or send us feedback.' }
  ]
});
