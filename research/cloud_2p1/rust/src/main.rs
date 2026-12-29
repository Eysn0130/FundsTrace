use std::io::{self, Read};
fn main() -> Result<(), Box<dyn std::error::Error>> {
    // One bounded, typed request per process. No file names or network endpoints.
    let mut input = Vec::new();
    io::stdin().take(4_194_305).read_to_end(&mut input)?;
    if input.len() > 4_194_304 {
        return Err("evidence over budget".into());
    }
    let request = serde_json::from_slice(&input)?;
    let result = fundstrace_evidence::evaluate(request);
    serde_json::to_writer(io::stdout().lock(), &result)?;
    Ok(())
}
