const path = require("path");
const CopyWebpackPlugin = require("copy-webpack-plugin");

module.exports = {
  entry: "./src/index.js",
  output: {
    path: path.resolve(__dirname, "dist"),
    filename: "main.js",
    hashFunction: "sha256",
  },
  resolve: {
    symlinks: false,
    alias: {
      react: path.resolve(__dirname, "node_modules/react"),
      "react-dom": path.resolve(__dirname, "node_modules/react-dom"),
    },
  },
  module: {
    rules: [
      {
        test: /\.css$/,
        use: ["style-loader", "css-loader"],
      },
    ],
  },
  plugins: [
    new CopyWebpackPlugin([
      { from: "index.html", to: "index.html" },
      {
        from: path.resolve(__dirname, "../../samples/sports-kit-loan-form.pdf"),
        to: "sample.pdf",
      },
      {
        from: require.resolve("pdfjs-dist/build/pdf.worker.min.mjs"),
        to: "pdf.worker.min.mjs",
      },
      // harfbuzz.wasm and the font, for Hindi in fillable forms (see the README).
      {
        from: path.resolve(__dirname, "node_modules/pdf-toolkit-viewer/dist/hindi"),
        to: "hindi",
      },
    ]),
  ],
};
