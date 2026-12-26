() => {
  const el = query => document.querySelector(query);
  const rect = query => el(query).getBoundingClientRect();
  const center = r => [r.left + r.width / 2, r.top + r.height / 2];
  const desk = el("#desk"), paper = rect("#desk"), board = rect("#stage");
  const art = rect("#celCanvas"), pots = rect("#paletteRow"), shade = rect("#shadow");
  const morph = rect("[data-demo=morph]"), open = rect("#openBtn");
  const topScale = 1280 / (open.right - morph.left + 22);
  const cameras = {
    stage: [board.right + 12 - 640 / 1.28, center(board)[1], 1.28],
    pots: [pots.left + pots.width / 6 + 2, pots.top + 57.5, 4.50],
    close: [art.left + 405, art.top + 229, 1.75],
    desk: [...center(paper), .8],
    shadow: [...center(shade), 720 / (shade.height + 12)],
    top: [(morph.left + open.right) / 2 + 5, 30, topScale],
    gap: [board.right - 282, board.bottom - 137, 2.56],
  };
  desk.style.transformOrigin = "0 0";
  const go = name => {
    if (name === "ship") {
      const ship = rect("#ship");
      const scale = ship.width / el("#ship").offsetWidth;
      const box = rect("#desk");
      const x = (ship.left + ship.width / 2 - box.left) / scale;
      const y = (ship.top - box.top) / scale;
      cameras.ship = [x + 19, y + 104, 3.34];
    }
    const [x,y,z] = cameras[name];
    const dx = 640 - z*x + (z - 1)*paper.left;
    const dy = 360 - z*y + (z - 1)*paper.top;
    desk.style.transform = "translate(" + dx + "px," + dy + "px) scale(" + z + ")";
  };
  const point = ([x,y]) => {
    const c = rect("#celCanvas");
    return [c.x + (x+.5)*c.width/768, c.y + (y+.5)*c.height/480];
  };
  const sun = deg => {
    const t = deg * Math.PI/180;
    const p = new DOMPoint(62 + 54.5*Math.cos(t), 62 + 54.5*Math.sin(t));
    const {x,y} = p.matrixTransform(el("#lightPuck svg").getScreenCTM());
    return [x,y];
  };
  const color = hex => {
    const input = el("#styleColorInput");
    input.value = hex;
    for (const type of ["input", "change"]) input.dispatchEvent(new Event(type, {bubbles: true}));
  };
  window.camera = {go, point, sun, color, center: selector => center(rect(selector))};
  return cameras;
}
