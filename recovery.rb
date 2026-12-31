require "json"

module Recovery
  def self.apply(bundle, group)
    data = IO.popen(["/usr/bin/python3", "-IB", File.join(__dir__, "recovery.py"), group], &:read)
    raise "Cannot load recovery declarations" unless $?.success?
    formulae, casks, apps, taps = JSON.parse(data)
    taps.each { |name, url| bundle.tap name, url }
    formulae.each do |name|
      name.include?("/") ? bundle.brew(name, trusted: true) : bundle.brew(name)
    end
    casks.each do |name, guard|
      next if guard && File.directory?(guard)
      name.include?("/") ? bundle.cask(name, trusted: true) : bundle.cask(name)
    end
    apps.each do |id, (name, guard)|
      bundle.mas name, id: Integer(id) unless guard && File.directory?(guard)
    end
  end
end
